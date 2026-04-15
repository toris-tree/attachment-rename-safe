#!/usr/bin/env python3
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from bs4 import BeautifulSoup

ROOT = Path('/home/tori/.openclaw/workspace')
OUT = ROOT / 'data/ingredients/openfoodfacts_additives.json'
OFF_URL = 'https://world.openfoodfacts.org/additives.json?page_size=1000'
FDA_URL = 'https://www.fda.gov/food/food-additives-petitions/food-additive-status-list'

OUT.parent.mkdir(parents=True, exist_ok=True)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_existing():
    if not OUT.exists():
        return None
    try:
        return json.loads(OUT.read_text())
    except Exception:
        return None


def fetch_off():
    with urlopen(OFF_URL, timeout=30) as r:
        payload = json.loads(r.read().decode('utf-8'))
    tags = payload.get('tags', [])
    minimal = [{
        'id': t.get('id'),
        'name': t.get('name'),
        'products': t.get('products', 0)
    } for t in tags]
    return {
        'source': OFF_URL,
        'fetched_at': utcnow(),
        'count': payload.get('count', len(minimal)),
        'tags': minimal,
    }


def slugify(text: str) -> str:
    s = text.strip().lower()
    s = re.sub(r'[^a-z0-9]+', '-', s)
    s = re.sub(r'-+', '-', s).strip('-')
    return s or 'unknown'


def fetch_fda_fallback():
    with urlopen(FDA_URL, timeout=30) as r:
        html = r.read().decode('utf-8', 'replace')
    soup = BeautifulSoup(html, 'html.parser')
    table = soup.find('table')
    if not table:
        raise RuntimeError('FDA fallback page missing expected table')

    rows = table.find_all('tr')
    tags = []
    seen = set()
    for row in rows[1:]:
        cells = [c.get_text(' ', strip=True) for c in row.find_all(['td', 'th'])]
        if len(cells) < 2:
            continue
        substance = cells[1].strip()
        if not substance:
            continue
        key = substance.casefold()
        if key in seen:
            continue
        seen.add(key)
        tags.append({
            'id': f'fda:{slugify(substance)}',
            'name': substance,
            'products': 0,
            'cas': cells[0].strip() if cells else '',
            'technical_effect': cells[2].strip() if len(cells) > 2 else '',
            'cfr': cells[3].strip() if len(cells) > 3 else '',
        })

    return {
        'source': FDA_URL,
        'fetched_at': utcnow(),
        'count': len(tags),
        'tags': tags,
        'fallback': True,
        'fallback_reason': 'Open Food Facts unavailable and no prior cache existed',
    }


def main():
    existing = load_existing()
    try:
        out = fetch_off()
        OUT.write_text(json.dumps(out, indent=2))
        print(f'Wrote {OUT} with {len(out["tags"])} additives from Open Food Facts')
        return
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
        print(f'Open Food Facts refresh failed: {e}')

    if existing is not None:
        print(f'Keeping existing cache at {OUT} from {existing.get("fetched_at", "unknown time")}')
        return

    try:
        out = fetch_fda_fallback()
        OUT.write_text(json.dumps(out, indent=2))
        print(f'Wrote {OUT} with {len(out["tags"])} additives from FDA fallback (no prior cache existed)')
        return
    except Exception as e:
        print(f'FDA fallback refresh failed: {e}')

    raise SystemExit('No ingredients cache could be fetched and no prior cache exists')


if __name__ == '__main__':
    main()
