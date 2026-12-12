#!/usr/bin/env python3
"""De AI Courant - benchmarks ophalen (draait wekelijks als GitHub Action).

Opvolger van benchmarks-ophalen.ps1 op de pc van Luuc. Haalt cijfers op bij:
  - Artificial Analysis (gratis API, sleutel in geheim AA_API_KEY)
  - Arena (arena.ai) leaderboard-dataset op Hugging Face (CC BY 4.0)
  - Epoch AI benchmarkdata (CC BY 4.0)
Schrijft dezelfde JSON-bestanden als het oude script in benchmarks/, plus
benchmarks/lijst.json (bestandsnamen + sha256) waarmee de Strato-site ziet wat nieuw is.
Een fout bij een bron raakt de andere bronnen niet; aan het eind volgt exitcode 1
zodat GitHub een mail stuurt.
Handmatig alles opnieuw: python scripts/benchmarks_ophalen.py --forceer
"""
import argparse, csv, hashlib, io, json, os, sys, time, urllib.parse, urllib.request, zipfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

AMS = ZoneInfo('Europe/Amsterdam')
NU = datetime.now(AMS).replace(microsecond=0)
VANDAAG = NU.strftime('%Y-%m-%d')
OPGEHAALD = NU.strftime('%Y-%m-%dT%H:%M:%S')
UA = {'User-Agent': 'ai-courant-benchmarks (+https://www.ai-courant.nl)'}
fouten = []


def log(t):
    print(f"{datetime.now(AMS):%Y-%m-%d %H:%M:%S} {t}", flush=True)


def getal(s):
    if s is None or isinstance(s, bool):
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip()
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        return None


def rond(x, n=1):
    if x is None:
        return None
    r = round(x, n)
    return int(r) if r == int(r) else r


def haal(url, headers=None, timeout=120, pogingen=3):
    for p in range(1, pogingen + 1):
        try:
            req = urllib.request.Request(url, headers={**UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            if p == pogingen:
                raise
            log(f"  poging {p} mislukt ({e}), opnieuw")
            time.sleep(5 * p)


def haal_json(url, headers=None, timeout=120):
    return json.loads(haal(url, headers, timeout).decode('utf-8'))


def schrijf(pad, obj):
    tmp = pad + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, pad)


def lees(pad):
    try:
        with open(pad, encoding='utf-8-sig') as f:
            return json.load(f)
    except Exception:
        return None


def is_oud(pad, forceer, dagen):
    if forceer or not os.path.exists(pad):
        return True
    j = lees(pad)
    try:
        t = datetime.fromisoformat(j['opgehaald']).replace(tzinfo=AMS)
    except Exception:
        return True
    return NU - t >= timedelta(days=dagen)


# ---------------- 1. Artificial Analysis ----------------
def artificial_analysis(doel, forceer, dagen):
    bestaand = sorted(f for f in os.listdir(doel) if f.startswith('aa-') and f.endswith('.json') and len(f) == 18)
    if bestaand and not forceer:
        laatste = datetime.strptime(bestaand[-1][3:13], '%Y-%m-%d').replace(tzinfo=AMS)
        if NU - laatste < timedelta(days=dagen):
            log(f"AA: laatste momentopname {bestaand[-1]} is recent genoeg")
            return
    key = os.environ.get('AA_API_KEY', '').strip()
    if not key:
        log("AA: geen geheim AA_API_KEY ingesteld, overgeslagen")
        print("::warning::Artificial Analysis overgeslagen: zet de API-sleutel als repository secret AA_API_KEY")
        return
    alle, page, r = [], 1, {}
    while True:
        r = haal_json(f"https://artificialanalysis.ai/api/v2/language/models/free?page={page}", {'x-api-key': key}, 60)
        alle += r.get('data') or []
        page += 1
        if not (r.get('pagination') or {}).get('has_more') or page > 15:
            break
    modellen = []
    for m in alle:
        ii = getal((m.get('evaluations') or {}).get('artificial_analysis_intelligence_index'))
        if ii is None:
            continue
        pr = m.get('pricing') or {}
        pin, pout = getal(pr.get('price_1m_input_tokens')), getal(pr.get('price_1m_output_tokens'))
        mix = rond((3 * pin + pout) / 4, 4) if pin is not None and pout is not None else None
        kost = m.get('artificial_analysis_intelligence_index_cost')
        modellen.append({
            'naam': str(m.get('name') or ''), 'slug': str(m.get('slug') or ''),
            'maker': str((m.get('model_creator') or {}).get('name') or ''),
            'uit': str(m.get('release_date') or ''), 'index': rond(ii, 1),
            'pin': rond(pin, 6), 'pout': rond(pout, 6), 'mix': mix,
            'test': getal(kost.get('total_cost')) if isinstance(kost, dict) else None,
            'snel': getal((m.get('performance') or {}).get('median_output_tokens_per_second')),
        })
    modellen.sort(key=lambda x: -x['index'])
    modellen = modellen[:80]
    if len(modellen) < 5:
        raise RuntimeError(f"te weinig modellen met een score ({len(modellen)})")
    schrijf(os.path.join(doel, f"aa-{VANDAAG}.json"), {
        'bron': 'Artificial Analysis', 'url': 'https://artificialanalysis.ai', 'opgehaald': OPGEHAALD,
        'indexVersie': str(r.get('intelligence_index_version') or ''), 'modellen': modellen})
    log(f"AA: {len(modellen)} modellen opgeslagen in aa-{VANDAAG}.json")


# ---------------- 2. Arena (Hugging Face dataset) ----------------
def arena(doel, forceer, dagen):
    pad = os.path.join(doel, 'arena.json')
    oud = lees(pad)
    onvolledig = bool(oud) and oud.get('compleet') is False
    if not is_oud(pad, forceer, dagen) and not onvolledig:
        log("Arena: arena.json is recent genoeg")
        return
    per_datum, top, vanaf = {}, [], ''
    if oud and oud.get('reeks') and not forceer:
        for r in oud['reeks']:
            per_datum[str(r['d'])] = {o: {'s': v['s'], 'm': v['m']} for o, v in (r.get('makers') or {}).items()}
        vanaf = str(oud.get('laatste') or '')
        top = oud.get('top') or []
    filt = '"category"=\'overall\' AND "rank"<=10'
    if vanaf:
        filt += f' AND "leaderboard_publish_date">\'{vanaf}\''
    basis = ('https://datasets-server.huggingface.co/filter?dataset=lmarena-ai/leaderboard-dataset&config=text&split=full'
             f'&where={urllib.parse.quote(filt, safe="")}&orderby={urllib.parse.quote(chr(34) + "leaderboard_publish_date" + chr(34), safe="")}')
    rijen, offset, totaal, start, compleet = [], 0, 1, time.time(), True
    while offset < totaal and offset < 20000:
        if time.time() - start > 20 * 60:
            compleet = False
            log("Arena: tijdslimiet, volgende keer verder")
            break
        try:
            r = haal_json(f"{basis}&offset={offset}&length=100", timeout=180)
        except Exception as e:
            compleet = False
            log(f"Arena: gestopt bij rij {offset} ({e}), volgende keer verder")
            break
        totaal = int(r.get('num_rows_total') or 0)
        nieuw = [x['row'] for x in r.get('rows') or []]
        rijen += nieuw
        if not nieuw:
            break
        offset += 100
        time.sleep(0.3)
    if not compleet and rijen:
        half = str(rijen[-1].get('leaderboard_publish_date'))
        rijen = [x for x in rijen if str(x.get('leaderboard_publish_date')) != half]
    for x in rijen:
        d, o = str(x.get('leaderboard_publish_date')), str(x.get('organization') or '').lower()
        sc = getal(x.get('rating'))
        if not o or sc is None:
            continue
        per_datum.setdefault(d, {})
        if o not in per_datum[d] or per_datum[d][o]['s'] < sc:
            per_datum[d][o] = {'s': rond(sc, 1), 'm': str(x.get('model_name') or '')}
    if not per_datum:
        raise RuntimeError("nog geen gegevens binnen")
    datums = sorted(per_datum)
    reeks = [{'d': d, 'makers': {o: per_datum[d][o] for o in sorted(per_datum[d])}} for d in datums]
    laatste = datums[-1]
    nieuw_top = sorted((x for x in rijen if str(x.get('leaderboard_publish_date')) == laatste),
                       key=lambda x: (getal(x.get('rank')) or 99, -(getal(x.get('rating')) or 0)))[:10]
    if nieuw_top:
        top = [{'rang': int(getal(x.get('rank')) or 0), 'model': str(x.get('model_name') or ''),
                'maker': str(x.get('organization') or '').lower(), 'score': rond(getal(x.get('rating')), 1),
                'stemmen': int(getal(x.get('vote_count')) or 0)} for x in nieuw_top]
    schrijf(pad, {'bron': 'Arena (arena.ai), leaderboard-dataset',
                  'url': 'https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset', 'licentie': 'CC BY 4.0',
                  'config': 'text', 'categorie': 'overall', 'opgehaald': OPGEHAALD, 'compleet': compleet,
                  'laatste': laatste, 'top': top, 'reeks': reeks})
    log(f"Arena: {len(rijen)} nieuwe rijen, {len(datums)} publicaties, laatste {laatste}, compleet={compleet}")


# ---------------- 3. Epoch AI (ECI) ----------------
def kol(namen, kandidaten):
    for k in kandidaten:
        if k in namen:
            return k
    return None


def epoch(doel, forceer, dagen):
    pad = os.path.join(doel, 'epoch.json')
    if not is_oud(pad, forceer, dagen):
        log("Epoch: epoch.json is recent genoeg")
        return
    z = zipfile.ZipFile(io.BytesIO(haal('https://epoch.ai/data/benchmark_data.zip', timeout=180)))
    csvs = [n for n in z.namelist() if n.lower().endswith('.csv')]
    naam = next((n for n in csvs if os.path.basename(n) == 'eci_scores.csv'), None) or \
        next((n for n in csvs if 'capabilities_index' in os.path.basename(n).lower() or 'eci' in os.path.basename(n).lower()), None)
    if not naam:
        raise RuntimeError("geen ECI-bestand gevonden in de zip")
    data = list(csv.DictReader(io.StringIO(z.read(naam).decode('utf-8-sig'))))
    if not data:
        raise RuntimeError("ECI-bestand is leeg")
    namen = list(data[0].keys())
    k_score = kol(namen, ['eci', 'ECI Score', 'ECI score', 'eci_score'])
    k_naam = kol(namen, ['Display name', 'Model', 'Model name', 'model', 'Model version'])
    k_datum = kol(namen, ['Release date', 'release_date', 'Date', 'date'])
    k_org = kol(namen, ['Organization', 'organization', 'Organisation'])
    if not k_score or not k_naam:
        raise RuntimeError("kolommen niet herkend: " + ', '.join(namen))
    best = {}
    for rij in data:
        s, n = getal(rij.get(k_score)), str(rij.get(k_naam) or '').strip()
        if s is None or not n:
            continue
        if n not in best or best[n]['score'] < s:
            best[n] = {'naam': n, 'maker': str(rij.get(k_org) or '').strip() if k_org else '',
                       'uit': str(rij.get(k_datum) or '').strip()[:10] if k_datum else '', 'score': rond(s, 1)}
    lijst = sorted(best.values(), key=lambda x: -x['score'])[:250]
    schrijf(pad, {'bron': 'Epoch AI, Capabilities Index (ECI)', 'url': 'https://epoch.ai/eci', 'licentie': 'CC BY 4.0',
                  'bestand': os.path.basename(naam), 'opgehaald': OPGEHAALD, 'modellen': lijst})
    log(f"Epoch: {len(lijst)} modellen uit {os.path.basename(naam)}")


def maak_lijst(doel):
    bestanden = {}
    for f in sorted(os.listdir(doel)):
        if f.endswith('.json') and f != 'lijst.json':
            with open(os.path.join(doel, f), 'rb') as h:
                bestanden[f] = hashlib.sha256(h.read()).hexdigest()
    pad = os.path.join(doel, 'lijst.json')
    oud = lees(pad) or {}
    if oud.get('bestanden') == bestanden:
        return
    schrijf(pad, {'bijgewerkt': OPGEHAALD, 'bestanden': bestanden})
    log(f"lijst.json bijgewerkt ({len(bestanden)} bestanden)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--doel', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'benchmarks'))
    ap.add_argument('--forceer', action='store_true')
    ap.add_argument('--dagen', type=int, default=6)
    a = ap.parse_args()
    doel = os.path.normpath(a.doel)
    os.makedirs(doel, exist_ok=True)
    log(f"start, doelmap {doel}")
    for naam, fn in (('AA', artificial_analysis), ('Arena', arena), ('Epoch', epoch)):
        try:
            fn(doel, a.forceer, a.dagen)
        except Exception as e:
            log(f"{naam}: FOUT {e}")
            print(f"::error::{naam}: {e}")
            fouten.append(naam)
    maak_lijst(doel)
    log("klaar" + (f", met fouten bij {', '.join(fouten)}" if fouten else ""))
    sys.exit(1 if fouten else 0)


if __name__ == '__main__':
    main()
