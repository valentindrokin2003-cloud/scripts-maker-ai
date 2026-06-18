"""REST client for Sber CRM.

Pure stdlib (urllib.request) to match the project's stdlib-first style
(ui_server.py uses http.server, not Flask/FastAPI).

Auth: cookie-based, loaded from a Playwright state file produced by
``scripts/sbercrm_login.py``. When cookies expire (HTTP 401) the caller
should re-run the login script.
"""

from __future__ import annotations

import json
import logging
import os
import ssl
from dataclasses import dataclass
from http.cookiejar import Cookie, CookieJar
from pathlib import Path
from typing import Any, Iterable
from urllib import error, parse, request

logger = logging.getLogger(__name__)


def _build_ssl_context() -> ssl.SSLContext:
    """Build an SSL context for CRM requests.

    Sber CRM sits behind a corporate proxy with a self-signed CA that may not
    be in Python's default cert bundle (especially on macOS where Python
    doesn't always use the Keychain). Strategy:
      1. Try the default verified context first.
      2. Allow opt-out via ``SBERCRM_VERIFY_SSL=0`` env var for environments
         where the corporate CA isn't trusted by Python.
    """
    if os.getenv("SBERCRM_VERIFY_SSL", "1") == "0":
        logger.warning(
            "SBERCRM_VERIFY_SSL=0: SSL certificate verification DISABLED. "
            "Use only inside trusted corporate networks."
        )
        return ssl._create_unverified_context()
    return ssl.create_default_context()

BASE_URL = "https://app.sbercrm.com"

# Entity IDs discovered during API exploration (see docs/sbercrm_integration_report.md).
ENTITY_ZAPROSY_RO = "cfb6a476-a06b-11ed-96a0-0050560a2fcc"
PRODUCT_PODBOR_B2B_ID = "26d3913d-a03d-421d-9dad-f32b50d4abfe"
PRODUCT_PODBOR_B2B_NAME = "Подбор контрагентов B2B"

DEFAULT_AUTH_PATH = Path.home() / ".sbercrm" / "auth.json"
DEFAULT_TIMEOUT = 60
DEFAULT_RETRIES = 3
RETRY_BACKOFF_SECONDS = 2.0  # doubled on each retry: 2s, 4s, 8s


class CRMError(Exception):
    """Generic CRM API error."""


class CRMAuthExpired(CRMError):
    """Cookies/tokens no longer valid — caller must re-login."""


@dataclass(frozen=True)
class B2BRequest:
    """Subset of a «Запрос РО» record relevant for the B2B pipeline."""

    record_id: str
    name: str
    reg_number: str | None
    state: str | None
    owner: str | None
    organization_id: str | None
    organization_name: str | None
    product: str | None
    sub_product: str | None
    territorial_bank: str | None
    customer_segment: str | None
    comment: str | None
    deadline: str | None
    created_date: str | None
    web_url: str

    @property
    def name_safe(self) -> str:
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in self.name)
        return safe.strip("_")[:80] or f"request_{self.record_id[:8]}"


@dataclass(frozen=True)
class CRMFile:
    key: str
    name: str
    size: int
    type: str
    created_date: str | None


def _load_cookies_from_state(state_path: Path) -> CookieJar:
    """Load cookies from a Playwright ``storageState`` JSON file."""
    if not state_path.exists():
        raise CRMError(
            f"Auth file not found: {state_path}. "
            "Run `python scripts/sbercrm_login.py` first to log into Sber CRM."
        )

    payload = json.loads(state_path.read_text(encoding="utf-8"))
    jar = CookieJar()
    for cookie_data in payload.get("cookies", []):
        cookie = Cookie(
            version=0,
            name=cookie_data["name"],
            value=cookie_data["value"],
            port=None,
            port_specified=False,
            domain=cookie_data.get("domain", "app.sbercrm.com"),
            domain_specified=True,
            domain_initial_dot=cookie_data.get("domain", "").startswith("."),
            path=cookie_data.get("path", "/"),
            path_specified=True,
            secure=cookie_data.get("secure", False),
            expires=cookie_data.get("expires"),
            discard=False,
            comment=None,
            comment_url=None,
            rest={},
            rfc2109=False,
        )
        jar.set_cookie(cookie)
    return jar


class CRMClient:
    """Thin wrapper around the four CRM REST endpoints we need."""

    def __init__(
        self,
        auth_path: Path | str = DEFAULT_AUTH_PATH,
        *,
        timeout: int = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
    ) -> None:
        self.auth_path = Path(auth_path).expanduser()
        self.timeout = timeout
        self.retries = max(1, retries)
        self._cookie_jar = _load_cookies_from_state(self.auth_path)
        self._ssl_context = _build_ssl_context()
        https_handler = request.HTTPSHandler(context=self._ssl_context)
        cookie_handler = request.HTTPCookieProcessor(self._cookie_jar)
        self._opener = request.build_opener(cookie_handler, https_handler)

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict | None = None,
        params: dict | None = None,
        stream: bool = False,
    ) -> Any:
        url = f"{BASE_URL}{path}"
        if params:
            url = f"{url}?{parse.urlencode(params, doseq=True)}"

        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 1):
            req = request.Request(url, data=data, method=method, headers=headers)
            try:
                response = self._opener.open(req, timeout=self.timeout)
                break  # success
            except error.HTTPError as exc:
                if exc.code == 401:
                    raise CRMAuthExpired(
                        "Auth expired. Re-run `python scripts/sbercrm_login.py`."
                    ) from exc
                if exc.code in (502, 503, 504) and attempt < self.retries:
                    # Transient server error — retry.
                    last_exc = exc
                    self._sleep_before_retry(attempt, path, exc.code)
                    continue
                payload = self._safe_read(exc)
                raise CRMError(
                    f"CRM API {method} {path} failed: HTTP {exc.code}: {payload[:300]}"
                ) from exc
            except (error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                if attempt < self.retries:
                    last_exc = exc
                    self._sleep_before_retry(attempt, path, type(exc).__name__)
                    continue
                raise CRMError(
                    f"Network error calling CRM {method} {path} after {self.retries} attempts: {exc}"
                ) from exc
        else:
            # All retries exhausted without break — shouldn't normally reach here.
            raise CRMError(
                f"CRM {method} {path} exhausted {self.retries} retries: {last_exc}"
            )

        if stream:
            return response

        raw = response.read().decode("utf-8")
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw

    @staticmethod
    def _safe_read(response: Any) -> str:
        try:
            return response.read().decode("utf-8")[:500]
        except Exception:
            return ""

    def _sleep_before_retry(self, attempt: int, path: str, reason: Any) -> None:
        """Backoff before next retry attempt. Logs and sleeps with exponential grow."""
        delay = RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1))
        logger.warning(
            "CRM request %s failed (attempt %d/%d, %s) — retrying in %.1fs",
            path,
            attempt,
            self.retries,
            reason,
            delay,
        )
        import time as _time
        _time.sleep(delay)

    # ----------------------------------------------------------------- list

    def list_b2b_requests(
        self,
        *,
        page_size: int = 50,
        max_records: int = 100,
    ) -> list[B2BRequest]:
        """List recent «Подбор контрагентов B2B» requests, newest first."""
        results: list[B2BRequest] = []
        page_num = 1
        while len(results) < max_records:
            body = {
                "paging": {"pageNum": page_num, "itemsPerPage": page_size},
                "filter": [
                    {
                        "field": "podprodukt$c",
                        "operation": "in",
                        "value": [PRODUCT_PODBOR_B2B_ID],
                        "show": False,
                    }
                ],
                "sorting": {"field": "createdDate", "operation": "desc"},
            }
            payload = self._request(
                "POST",
                f"/react-gateway/api/core/data/{ENTITY_ZAPROSY_RO}/list",
                body=body,
            )
            rows = payload.get("data", []) if isinstance(payload, dict) else []
            if not rows:
                break
            results.extend(self._record_to_b2b_request(row) for row in rows)
            paging = payload.get("paging", {})
            if page_num >= paging.get("totalPageAmount", page_num):
                break
            page_num += 1
        return results[:max_records]

    @staticmethod
    def _record_to_b2b_request(row: dict) -> B2BRequest:
        ref = row.get("organizacziya$c") or {}
        owner = row.get("owner") or {}
        state = row.get("state") or {}
        product = row.get("produkt$c") or {}
        sub_product = row.get("podprodukt$c") or {}
        bank = row.get("territorialnyj_bank$c") or {}
        segment = row.get("segment_klienta$c") or {}

        record_id = row.get("id", "")
        return B2BRequest(
            record_id=record_id,
            name=row.get("name", "") or "",
            reg_number=row.get("registraczionnyj_nomer$c"),
            state=state.get("label"),
            owner=owner.get("name"),
            organization_id=ref.get("id"),
            organization_name=ref.get("name"),
            product=product.get("name"),
            sub_product=sub_product.get("name"),
            territorial_bank=bank.get("name") if isinstance(bank, dict) else None,
            customer_segment=segment.get("name") if isinstance(segment, dict) else None,
            comment=row.get("kommentarij$c"),
            deadline=row.get("krajnij_srok$c"),
            created_date=row.get("createdDate"),
            web_url=f"{BASE_URL}/#/e/zaprosy_ro$c/{record_id}",
        )

    # ------------------------------------------------------- card / details

    def get_request_card(self, record_id: str) -> dict:
        """Return the full card payload for a single request.

        The list endpoint already exposes most fields, but the INN/KPP
        are only present on the card. We extract them here.
        """
        return self._request(
            "GET",
            f"/react-gateway/api/core/data/{ENTITY_ZAPROSY_RO}/{record_id}",
        )

    def get_request(self, record_id: str) -> B2BRequest:
        """Return B2BRequest metadata for a single record (regardless of list)."""
        card = self.get_request_card(record_id)
        return self._record_to_b2b_request(card)

    def get_inn(self, record_id: str) -> str | None:
        """Fetch the INN of the client organisation for a request.

        Tries the card first; falls back to the linked Organization entity.
        """
        card = self.get_request_card(record_id)
        inn = self._extract_inn_from_card(card)
        if inn:
            return inn

        org_ref = card.get("organizacziya$c") or {}
        org_id = org_ref.get("id")
        if org_id:
            return self._get_organization_inn(org_id)
        return None

    @staticmethod
    def _extract_inn_from_card(card: dict) -> str | None:
        for key in ("inn$c", "inn", "inn_kpp$c"):
            value = card.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, dict) and value.get("value"):
                return str(value["value"]).strip()
        return None

    def _get_organization_inn(self, organization_id: str) -> str | None:
        try:
            payload = self._request(
                "GET",
                f"/react-gateway/api/core/data/fa95a57c-84d8-11ec-9cc2-0050560a2fcc/{organization_id}",
            )
        except CRMError as exc:
            logger.warning("Failed to fetch organization %s: %s", organization_id, exc)
            return None
        return self._extract_inn_from_card(payload)

    # ----------------------------------------------------------------- files

    def list_files(self, record_id: str) -> list[CRMFile]:
        """List files attached to a request's root folder."""
        payload = self._request(
            "GET",
            f"/react-gateway/api/core/file-storage/{ENTITY_ZAPROSY_RO}/{record_id}/folder",
        )
        files = payload.get("files", []) if isinstance(payload, dict) else []
        return [self._file_meta_to_crm_file(f) for f in files]

    @staticmethod
    def _file_meta_to_crm_file(meta: dict) -> CRMFile:
        return CRMFile(
            key=meta.get("key", ""),
            name=meta.get("fileName") or meta.get("name") or "",
            size=int(meta.get("size", 0) or 0),
            type=meta.get("type", "") or "",
            created_date=meta.get("createdDate"),
        )

    def download_file(self, key: str, dest: Path | str) -> Path:
        """Stream-download a file by its storage key."""
        dest_path = Path(dest)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        response = self._request(
            "GET",
            "/react-gateway/api/file-storage/v1/file/download",
            params={"key": key},
            stream=True,
        )
        with open(dest_path, "wb") as f:
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                f.write(chunk)
        return dest_path

    def find_brief_for_request(self, record_id: str) -> CRMFile | None:
        """Pick the most likely Excel brief from the request's files.

        Heuristics, in order:
        1. ``.xlsx`` files whose name mentions ТЗ / БРИФ / TZ / BRIEF
        2. Any ``.xlsx`` file
        3. ``.xls`` fallback
        Returns ``None`` if no candidate found.
        """
        files = self.list_files(record_id)
        if not files:
            return None

        def name_marker(file: CRMFile) -> bool:
            lower = file.name.lower()
            return any(marker in lower for marker in ("тз", "бриф", "tz", "brief"))

        xlsx = [f for f in files if f.type.lower() == "xlsx" or f.name.lower().endswith(".xlsx")]
        xls = [f for f in files if f.type.lower() == "xls" or f.name.lower().endswith(".xls")]

        marked = [f for f in xlsx if name_marker(f)]
        if marked:
            return marked[0]
        if xlsx:
            return xlsx[0]
        if xls:
            return xls[0]
        return None

    # ----------------------------------------------------- bulk convenience

    def fetch_brief_bundle(
        self,
        record_id: str,
        dest_dir: Path | str,
    ) -> dict:
        """Download the brief + collect card metadata in a single call.

        Returns a dict suitable for handing off to ``excel_enricher`` and
        ``run_pipeline``.
        """
        dest_path = Path(dest_dir)
        dest_path.mkdir(parents=True, exist_ok=True)

        request_meta = self.get_request(record_id)
        inn = self.get_inn(record_id)
        brief_file = self.find_brief_for_request(record_id)
        if brief_file is None:
            raise CRMError(f"No Excel brief found on request {record_id}")

        brief_path = dest_path / f"{request_meta.name_safe}.xlsx"
        self.download_file(brief_file.key, brief_path)

        return {
            "request": request_meta,
            "inn": inn,
            "brief_path": brief_path,
            "brief_file": brief_file,
        }


__all__ = [
    "B2BRequest",
    "CRMClient",
    "CRMError",
    "CRMFile",
    "CRMAuthExpired",
    "DEFAULT_AUTH_PATH",
    "ENTITY_ZAPROSY_RO",
    "PRODUCT_PODBOR_B2B_ID",
    "PRODUCT_PODBOR_B2B_NAME",
    "BASE_URL",
]
