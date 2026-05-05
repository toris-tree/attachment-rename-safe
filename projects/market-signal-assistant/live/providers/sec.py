from __future__ import annotations
from .base import CachedHttpProvider, ProviderResult
import re


class SecCompanyFactsProvider(CachedHttpProvider):
    provider_name = "sec_companyfacts"

    def companyfacts(self, cik: str) -> ProviderResult:
        cik10 = str(cik).strip().zfill(10)
        return self.get_json(
            f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json",
            headers={"User-Agent": self.config.user_agent(self.provider_name)},
        )


class SecSubmissionsProvider(CachedHttpProvider):
    provider_name = "sec_submissions"

    def submissions(self, cik: str) -> ProviderResult:
        cik10 = str(cik).strip().zfill(10)
        return self.get_json(
            f"https://data.sec.gov/submissions/CIK{cik10}.json",
            headers={"User-Agent": self.config.user_agent(self.provider_name)},
        )

    def company_tickers(self) -> ProviderResult:
        return self.get_json(
            "https://www.sec.gov/files/company_tickers.json",
            headers={"User-Agent": self.config.user_agent(self.provider_name)},
        )

    def filing_text(self, cik: str, accession_number: str, primary_document: str) -> ProviderResult:
        cik_int = str(int(str(cik).strip()))
        acc = str(accession_number).replace("-", "")
        return self.get_text(
            f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc}/{primary_document}",
            headers={"User-Agent": self.config.user_agent(self.provider_name)},
        )


def parse_recent_filings(result: ProviderResult, forms: set[str] | None = None, limit: int = 25) -> list[dict]:
    if not getattr(result, "available", getattr(result, "ok", False)) or not isinstance(result.data, dict):
        return []
    recent = result.data.get("filings", {}).get("recent", {})
    form_list = recent.get("form") or []
    forms = forms or {"8-K", "10-Q", "10-K"}
    out = []
    for i, form in enumerate(form_list):
        if form not in forms:
            continue
        out.append({
            "form": form,
            "filing_date": (recent.get("filingDate") or [None])[i],
            "report_date": (recent.get("reportDate") or [None])[i],
            "accession_number": (recent.get("accessionNumber") or [None])[i],
            "primary_document": (recent.get("primaryDocument") or [None])[i],
        })
        if len(out) >= limit:
            break
    return out


def ticker_to_cik(result: ProviderResult, symbol: str) -> str | None:
    if not getattr(result, "available", getattr(result, "ok", False)) or not isinstance(result.data, dict):
        return None
    sym = symbol.upper()
    for item in result.data.values():
        if str(item.get("ticker", "")).upper() == sym:
            return str(item.get("cik_str", "")).zfill(10)
    return None


EVENT_PATTERNS: dict[str, tuple[str, ...]] = {
    "earnings": (r"\bearnings\b", r"results of operations", r"financial results"),
    "guidance": (r"\bguidance\b", r"outlook", r"forecast"),
    "dilution": (r"dilution", r"dilutive", r"convertible notes?"),
    "offering": (r"public offering", r"registered direct", r"at-the-market", r"\bATM offering\b"),
    "merger": (r"\bmerger\b", r"acquisition", r"business combination"),
    "bankruptcy": (r"bankruptcy", r"chapter 11", r"going concern"),
    "auditor_change": (r"dismissed.*independent registered", r"change in.*accountant", r"independent registered public accounting firm"),
}


def classify_filing_text(text: str | None) -> list[str]:
    if not text:
        return []
    sample = re.sub(r"\s+", " ", text[:250_000].lower())
    hits: list[str] = []
    for label, patterns in EVENT_PATTERNS.items():
        if any(re.search(p, sample, re.I) for p in patterns):
            hits.append(label)
    return sorted(set(hits))
