"""Cupra Danmark - privatleasing (nyt flow). Oversigten (/online-privatleasing/) har ét kort pr. model. Hver model har en
konfigurator (/online-privatleasing/konfigurator/<model>/), hvor man vælger km, førstegangsydelse og udstyrslinje, og så
viser hver linje og hver motor sin "fra"-pris (månedlig ydelse ekskl. forsikring, uden dyre farver).
Gebyr og løbetid læses fra betingelserne på siden. Nyprisen hentes fra prissiden på cupra.dk.
Bruger hjælpefunktioner fra den delte Semler-scraper (_semler.py)."""
import importlib.util, json, pathlib, re

_spec = importlib.util.spec_from_file_location("_semler", pathlib.Path(__file__).with_name("_semler.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)

BASE = "https://www.cupra.dk"
OVERVIEW = BASE + "/online-privatleasing/"
PRICE_BASE = BASE + "/prisliste"   # vejledende priser; fx /prisliste/raval/ (modelnavn uden "cupra-")
digits = S.digits

FAMILIES_JS = r"""() => [...document.querySelectorAll('article.sf-conversion-flow-card')].map(c => ({
  family: c.dataset.onlinePrivatleasingFamily || '',
  name: ((c.querySelector('.sf-conversion-flow-card-name') || {}).innerText || '').trim()})).filter(x => x.family)"""

STATE_JS = r"""() => {
  const q = sel => [...document.querySelectorAll(sel)];
  const txt = e => (e ? e.innerText.replace(/\s+/g, ' ').trim() : '');
  const opts = label => q('[role=radiogroup]').filter(g => g.getAttribute('aria-label') === label).flatMap(g => [...g.querySelectorAll('[role=radio]')]);
  const on = label => { const e = opts(label).find(b => b.getAttribute('aria-checked') === 'true'); return e ? (e.dataset.onlinePrivatleasingOption || '') : ''; };
  const trimOn = q('[role=radio][data-online-privatleasing-trim]').find(b => b.getAttribute('aria-checked') === 'true');
  return {
    km: on('Kørsel pr. år'), dp: on('Førstegangsydelse'), trim: trimOn ? trimOn.dataset.onlinePrivatleasingTrim : '',
    kms: opts('Kørsel pr. år').map(b => b.dataset.onlinePrivatleasingOption),
    dps: opts('Førstegangsydelse').map(b => b.dataset.onlinePrivatleasingOption),
    lines: q('[role=radio][data-online-privatleasing-trim]').map(b => ({trim: b.dataset.onlinePrivatleasingTrim,
        disabled: !!b.disabled || String(b.className).includes('disabled'), price: txt(b.querySelector('.sf-conversion-flow-line-price strong'))})),
    motors: q('[role=radio][data-online-privatleasing-variant]').map(b => ({id: b.dataset.onlinePrivatleasingVariant,
        name: txt(b.querySelector('.sf-conversion-flow-variant-trim')), price: txt(b.querySelector('.sf-conversion-flow-variant-price strong')),
        disabled: !!b.disabled}))
  };
}"""

CLICK_JS = r"""([label, attr, v]) => {
  const g = [...document.querySelectorAll('[role=radiogroup]')].find(x => x.getAttribute('aria-label') === label);
  if (!g) return false;
  const e = [...g.querySelectorAll('[role=radio]')].find(b => b.getAttribute(attr) === v);
  if (!e || e.disabled) return false;
  e.click();
  return true;
}"""

OPT, TRIM = "data-online-privatleasing-option", "data-online-privatleasing-trim"


async def goto(page, url):
    try:
        await page.goto(url, wait_until="networkidle", timeout=45000)
    except Exception:
        pass  # networkidle kan time ud; vi venter på indholdet i stedet
    await S.click_consent(page, S.REJECT)


async def settled_state(page, ok, timeout=8000):
    """Venter til siden viser den ønskede tilstand og er holdt op med at ændre sig. None, hvis den ikke nås."""
    last, t = None, 0
    while t < timeout:
        st = await page.evaluate(STATE_JS)
        sig = json.dumps(st, ensure_ascii=False)
        if ok(st) and sig == last:
            return st
        last = sig
        await page.wait_for_timeout(350)
        t += 350
    return None


async def click(page, label, attr, value):
    return await page.evaluate(CLICK_JS, [label, attr, str(value)])


# Prisboksene på cupra.dk: variantnavnet står nogle steder i kortet, andre steder (fx Tavascan) som en overskrift
# (<h2 class="sf-headline-sm">Plus</h2>) lige over kortet. Vi læser derfor kort og overskrifter i dokumentets rækkefølge.
PRICE_CARDS_JS = r"""() => {
  const out = []; let heading = '';
  document.querySelectorAll('h2.sf-headline-sm, .sf-card-auto').forEach(el => {
    const txt = e => e ? e.innerText.replace(/\s+/g, ' ').trim() : '';
    if (el.matches('h2.sf-headline-sm')) { heading = txt(el); return; }
    const item = [...el.querySelectorAll('.sf-card-auto-pricing-details-item')].find(i => /Vejledende pris/i.test(i.textContent));
    const d = item && item.querySelector('.sf-card-auto-pricing-details-item-description');
    if (d) out.push({title: txt(el.querySelector('.sf-card-auto-title-item')), desc: txt(el.querySelector('.sf-card-auto-description-item')),
                     heading, price: d.innerText});
  });
  return out;
}"""


def norm(text):
    return " ".join((text or "").split()).casefold()


def match_prices(rows, cards):
    """Sætter nypris på rækkerne. Opsummeringen har model 'CUPRA Raval' + variant 'Plus 135 hk'.
    1) Variant i kortet:       titel 'CUPRA Raval Plus' + '135 hk'        -> 'CUPRA Raval Plus 135 hk'
    2) Variant som overskrift: titel 'CUPRA Tavascan' + 'Plus' + '190 hk' -> 'CUPRA Tavascan Plus 190 hk' (eller 'Plus 190 hk')"""
    direct, by_heading = {}, {}
    for c in cards:
        price = digits(c["price"])
        if not price:
            continue
        if c["desc"]:
            direct[norm(f"{c['title']} {c['desc']}")] = price
        if c.get("heading"):
            by_heading[norm(f"{c['title']} {c['heading']} {c['desc']}")] = price
            by_heading[norm(f"{c['heading']} {c['desc']}")] = price
    for r in rows:
        full = norm(f"{r['model']} {r['variant']}")
        price = direct.get(full) or by_heading.get(full) or by_heading.get(norm(r["variant"]))
        if price:
            r["new_price"] = str(price)
    return sorted({f"{r['model']} {r['variant']}" for r in rows if not r["new_price"]})


async def read_terms(page):
    """Løbetid og afleveringsgebyr fra betingelserne på siden (standard: 48 mdr. og 600 kr.)."""
    text = await page.evaluate("document.body.innerText")
    fee = re.search(r"Afleveringsgebyr:?\s*([\d.]+)", text)
    months = re.search(r"\((\d+)\s*mdr\.\)", text)
    return (digits(fee.group(1)) if fee else 600, int(months.group(1)) if months else 48, bool(fee and months))


async def scrape_family(page, family, name, out):
    """Alle kombinationer af km, førstegangsydelse, udstyrslinje og motor for én model."""
    url = f"{BASE}/online-privatleasing/konfigurator/{family}/"
    await goto(page, url)
    st = await settled_state(page, lambda s: s["kms"] and s["dps"], timeout=30000)
    if not st:
        raise RuntimeError(f"fandt ikke valg for km og førstegangsydelse på {url}")
    fee, months, found = await read_terms(page)
    print(f"[cupra] {family}: km {st['kms']}, førstegangsydelse {st['dps']}, løbetid {months} mdr., gebyr {fee} kr."
          + ("" if found else " (standardværdier - betingelserne blev ikke fundet på siden)"))
    got, seen = 0, set()
    for km in st["kms"]:
        for dp in st["dps"]:
            await click(page, "Kørsel pr. år", OPT, km)
            await click(page, "Førstegangsydelse", OPT, dp)
            cur = await settled_state(page, lambda s: s["km"] == km and s["dp"] == dp and s["lines"])
            if not cur:
                print(f"[cupra] {family}: ingen udstyrslinjer ved {km} km og {dp} kr.")
                continue
            for line in [l for l in cur["lines"] if not l["disabled"] and digits(l["price"])]:
                await click(page, "Udstyrslinje", TRIM, line["trim"])
                tr = await settled_state(page, lambda s, t=line["trim"]: s["trim"] == t and s["motors"])
                if not tr:
                    print(f"[cupra] {family}: ingen motorer for {line['trim']} ved {km} km og {dp} kr.")
                    continue
                for m in [m for m in tr["motors"] if not m["disabled"] and digits(m["price"])]:
                    variant = f"{line['trim']} {m['name']}".strip()
                    key = (variant, km, dp)
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append({"model": name, "variant": variant, "monthly": str(digits(m["price"])), "down": str(digits(dp)),
                                "months": f"{months} mdr.", "km": f"{int(km):,}".replace(",", "."), "new_price": "", "fee": str(fee),
                                "link": f"{url}?km={km}&dp={dp}&trim={line['trim']}"})
                    got += 1
    return got


async def diagnose(page):
    print(f"[cupra] fandt ingen modelkort på {page.url} (sidetitel: {await page.title()!r})")
    info = await page.evaluate("""() => ({kort: document.querySelectorAll('article.sf-conversion-flow-card').length,
        gamle_kort: document.querySelectorAll('.card-model-leasing-list-item').length,
        flow: document.querySelectorAll('[class*=conversion-flow]').length,
        overskrifter: [...document.querySelectorAll('h1,h2,h3')].map(e => e.innerText.trim()).filter(Boolean).slice(0, 10)})""")
    print(f"[cupra] sidens opbygning: {info}")


async def scrape(page):
    S.TAG = "cupra"
    S.WARNINGS.clear()
    await goto(page, OVERVIEW)
    families, waited = [], 0
    while not families and waited < 30000:  # kortene bygges i browseren
        families = await page.evaluate(FAMILIES_JS)
        if not families:
            await page.mouse.wheel(0, 800)
            await page.wait_for_timeout(1000)
            waited += 1000
    if not families:
        await diagnose(page)
        raise RuntimeError("fandt ingen modeller på Cupras oversigt")
    print(f"[cupra] fandt {len(families)} modeller på oversigten: {[f['family'] for f in families]}")
    out = []
    for f in families:
        before = len(out)
        try:
            n = await scrape_family(page, f["family"], f["name"] or f["family"], out)
            print(f"[cupra] {f['family']}: {n} tilbud")
        except Exception as e:
            S.WARNINGS.append(f"{f['family']}: {(str(e).splitlines() or [repr(e)])[0][:120]}")
            print(f"[cupra] FEJL ved {S.WARNINGS[-1]}")
            continue
        # vejledende nypris fra modellens prisside (ligger på cupra.dk)
        price_url = f"{PRICE_BASE}/{f['family'].removeprefix('cupra-')}/"
        try:
            await goto(page, price_url)
            await page.wait_for_selector(".sf-card-auto-pricing-details-item", timeout=20000, state="attached")
            cards = await page.evaluate(PRICE_CARDS_JS)
            print(f"[cupra] {f['family']}: {len(cards)} vejledende priser fundet på {price_url}"
                  f" (overskrifter: {sorted({c['heading'] for c in cards if c['heading']})})")
            missing = match_prices(out[before:], cards)
        except Exception as e:
            print(f"[cupra] {f['family']}: ingen priser fundet på {price_url} ({(str(e).splitlines() or [repr(e)])[0][:80]})")
            missing = sorted({f"{r['model']} {r['variant']}" for r in out[before:]})
        if missing:
            print(f"[cupra] {f['family']}: nypris mangler for {missing} - læg dem i new_prices.yaml")
    if not out:
        raise RuntimeError("ingen leasingtilbud fundet" + (f" ({'; '.join(S.WARNINGS)})" if S.WARNINGS else ""))
    return out
