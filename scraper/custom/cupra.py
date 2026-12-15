"""Cupra Danmark - privatleasing. Flow: oversigt (/online-privatleasing/) -> model (?type=configuration) ->
udstyrsvariant (/<model>/<variant>/konfigurator/). På konfiguratorsiden vælges km (rullemenu) og førstegangsydelse
(kort med radioknap), og opsummeringen til højre viser ydelse, gebyrer og totalomkostninger.
Bruger hjælpefunktioner fra den delte Semler-scraper (_semler.py)."""
import importlib.util, pathlib, re

_spec = importlib.util.spec_from_file_location("_semler", pathlib.Path(__file__).with_name("_semler.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)

BASE = "https://www.cupra.dk"   # cupradanmark.dk sender videre hertil
OVERVIEW = BASE + "/online-privatleasing/"
PRICE_BASE = "https://www.cupra.dk/prisliste"   # vejledende priser; fx /prisliste/raval/ (modelnavn uden "cupra-")
CARD = ".card-model-leasing-list-item"
digits = S.digits

# Kortene til valg af førstegangsydelse indeholder alt: navn, variant, ydelse, udbetaling, løbetid og total.
CARDS_JS = r"""() => [...document.querySelectorAll('.card-model-configuration')].map(c => {
  const t = el => el ? el.innerText.replace(/\s+/g, ' ').trim() : '';
  return {model: t(c.querySelector('.card-headline h4')), variant: t(c.querySelector('.card-model')),
          period: t(c.querySelector('.card-leasing-period')),
          prices: [...c.querySelectorAll('.card-prices-item')].map(i => t(i)),
          disclaimer: t(c.querySelector('.card-disclaimer'))};
})"""


EXPLORE_JS = r"""() => {
  const txt = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
  const groups = [...document.querySelectorAll('[role=radiogroup]')].map(g => ({
    label: g.getAttribute('aria-label') || '',
    options: [...g.querySelectorAll('[role=radio]')].map(b => ({v: b.dataset.onlinePrivatleasingOption || '', t: txt(b).slice(0, 40), on: b.getAttribute('aria-checked') === 'true'}))}));
  const heads = [...document.querySelectorAll('h1,h2,h3,[class*=step-title],[class*=headline]')].map(txt).filter(Boolean).slice(0, 12);
  const prices = [...document.querySelectorAll('body *')].filter(e => e.children.length < 4 && txt(e).length < 120 &&
      /Mdl\.? ydelse|Månedlig ydelse|kr\.?\s*\/\s*md/i.test(txt(e))).slice(0, 8).map(e => ({c: String(e.className || '').slice(0, 50), t: txt(e)}));
  const btns = [...document.querySelectorAll('button, a.btn, [role=button]')].filter(b => b.offsetHeight > 0).map(txt).filter(Boolean).slice(0, 15);
  const cardEls = [...document.querySelectorAll('[class*="conversion-flow-card"]')].filter(e => e.offsetHeight > 0 && !e.parentElement.closest('[class*="conversion-flow-card"]'));
  const cards = cardEls.slice(0, 6).map(e => ({tag: e.tagName, cls: String(e.className).slice(0, 60), href: e.getAttribute('href') || '', t: txt(e).slice(0, 90)}));
  const first_card_html = cardEls.length ? cardEls[0].outerHTML.slice(0, 1500) : '';
  return {url: location.href, cards, first_card_html, gamle_kort: document.querySelectorAll('.card-model-leasing-list-item').length,
          flow: document.querySelectorAll('[class*=conversion-flow]').length, groups, heads, prices, btns};
}"""

# vælger første mulighed i hver radiogruppe uden valg og trykker på en 'Næste'-agtig knap (ingen bestilling)
ADVANCE_JS = r"""() => {
  let n = 0;
  document.querySelectorAll('[role=radiogroup]').forEach(g => {
    const opts = [...g.querySelectorAll('[role=radio]')];
    if (opts.length && !opts.some(o => o.getAttribute('aria-checked') === 'true')) { opts[0].click(); n++; }
  });
  const next = [...document.querySelectorAll('button, [role=button], a.btn')].find(b => b.offsetHeight > 0 &&
      /^(næste|fortsæt|videre|vælg|se priser|beregn)/i.test((b.innerText || '').trim()));
  if (next) { next.click(); n++; }
  if (n === 0) {  // ingen valg og ingen 'næste'-knap: tryk på det første kort (fx en model), som i en trin-for-trin-guide
    const card = [...document.querySelectorAll('[class*="conversion-flow-card"]')].find(e => e.offsetHeight > 0 && !e.parentElement.closest('[class*="conversion-flow-card"]'));
    if (card) { (card.matches('a, button') ? card : (card.querySelector('a[href], button') || card)).click(); n++; }
  }
  return n;
}"""


async def explore(page, steps=8):
    """Skriver i loggen, hvordan siden er bygget, og går de første trin igennem, så vi kan se det nye flow."""
    last = None
    for step in range(steps):
        info = await page.evaluate(EXPLORE_JS)
        print(f"[cupra] flow-trin {step}: {info}")
        sig = str(info)
        if sig == last:
            break
        last = sig
        try:
            if not await page.evaluate(ADVANCE_JS):
                break
        except Exception as e:
            print(f"[cupra] kunne ikke gå videre: {str(e)[:80]}")
            break
        await page.wait_for_timeout(1500)


async def wait_for_cards(page, timeout_ms=25000):
    """Venter på modelkortene uden at kræve, at det første kort er synligt (skjulte slides kan stå først)."""
    waited = 0
    while waited < timeout_ms:
        if await page.evaluate("document.querySelectorAll('.card-model-leasing-list-item').length"):
            return True
        await page.mouse.wheel(0, 800)
        await page.wait_for_timeout(1000)
        waited += 1000
    return False


async def goto(page, url):
    try:
        await page.goto(url, wait_until="networkidle", timeout=45000)
    except Exception:
        pass  # networkidle kan time ud; vi venter på indholdet i stedet
    await S.click_consent(page, S.REJECT)


async def scroll(page):
    for _ in range(5):
        await page.mouse.wheel(0, 1500)
        await page.wait_for_timeout(400)


async def slugs_on_page(page):
    hrefs = await page.eval_on_selector_all(f"{CARD} a[href]", "els => els.map(e => e.getAttribute('href'))")
    return {m.group(1) for h in hrefs if (m := re.search(r"/online-privatleasing/([^/?#]+)/?(?:[?#]|$)", h or ""))}


async def variants_on_page(page, slug):
    hrefs = await page.eval_on_selector_all(f"{CARD} a[href]", "els => els.map(e => e.getAttribute('href'))")
    return {m.group(1) for h in hrefs if (m := re.search(rf"/online-privatleasing/{re.escape(slug)}/([^/?#]+)/konfigurator", h or ""))}


def norm(text):
    return " ".join((text or "").split()).casefold()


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


async def settled_cards(page, prev_sig, timeout=6000):
    """Venter til kortene er opdateret efter et km-skift (ydelserne ændrer sig) og er holdt op med at ændre sig."""
    last, t = None, 0
    while t < timeout:
        cards = await page.evaluate(CARDS_JS)
        sig = [(c["prices"], c["disclaimer"]) for c in cards]
        if cards and sig == last and (sig != prev_sig or t >= 3000):
            return cards, sig
        last = sig
        await page.wait_for_timeout(400)
        t += 400
    return [], last


def card_row(c, km, url):
    """Én række ud fra et kort. Gebyr = samlet pris i leasingperioden - udbetaling - ydelse x måneder."""
    monthly = next((digits(x) for x in c["prices"] if x.startswith("Mdl")), None)
    down = next((digits(x) for x in c["prices"] if x.startswith("Første")), None)
    months = digits(c["period"])
    m = re.search(r"Samlet pris i leasingperioden \((\d+) mdr\.\) fra:\s*([\d.]+)", c["disclaimer"])
    if monthly is None or down is None or not months:
        return None
    fee = 0
    if m:
        fee = digits(m.group(2)) - down - monthly * (digits(m.group(1)) or months)
        if not 0 <= fee <= 10000:
            print(f"[cupra] ADVARSEL {c['model']} {c['variant']}: usædvanligt gebyr ({fee}) udledt af samlet pris {m.group(2)}")
            fee = max(0, fee)
    return {"model": c["model"], "variant": c["variant"], "monthly": str(monthly), "down": str(down),
            "months": f"{months} mdr.", "km": f"{km:,}".replace(",", "."), "new_price": "", "fee": str(fee), "link": url}


async def scrape_configurator(page, url, out):
    """Henter alle kombinationer af km og førstegangsydelse for én udstyrsvariant (aflæst direkte fra kortene)."""
    await goto(page, url)
    await page.wait_for_selector("#kilometer-options", timeout=30000)
    kms = [int(v) for v in await page.eval_on_selector_all(
        "#kilometer-options option", "els => els.map(e => e.value).filter(v => /^\\d+$/.test(v))")]
    got, prev_sig, bad = 0, None, []
    for km in kms:
        await page.select_option("#kilometer-options", str(km))
        cards, prev_sig = await settled_cards(page, prev_sig)
        if not cards:
            bad.append(km)
            continue
        for c in cards:
            row = card_row(c, km, url)
            if row:
                out.append(row); got += 1
            else:
                print(f"[cupra] kunne ikke aflæse kort ved {km} km: {c}")
    if bad:
        print(f"[cupra] ingen kort for udbetaling fundet ved {bad} km på {url} (valgt km: "
              f"{await page.eval_on_selector('#kilometer-options', 'e => e.value')!r}, "
              f"antal kort: {await page.locator('.card-model-configuration').count()})")
    return got


async def scrape(page):
    S.TAG = "cupra"
    S.WARNINGS.clear()
    await goto(page, OVERVIEW)
    if not await wait_for_cards(page):
        print(f"[cupra] fandt ikke de gamle modelkort på {page.url} (sidetitel: {await page.title()!r}). Siden ser ud til at være ændret:")
        await explore(page)
        raise RuntimeError("Cupra har ændret siden: modelkortene findes ikke længere (se linjerne 'flow-trin' ovenfor)")
    await scroll(page)
    models = sorted(await slugs_on_page(page))
    print(f"[cupra] fandt {len(models)} modeller på oversigten: {models}")
    out = []
    for slug in models:
        try:
            await goto(page, f"{BASE}/online-privatleasing/{slug}/?type=configuration")
            if not await wait_for_cards(page):
                raise RuntimeError(f"ingen udstyrsvarianter på modelsiden for {slug}")
            await scroll(page)
            variants = sorted(await variants_on_page(page, slug))
        except Exception as e:
            S.WARNINGS.append(f"{slug}: {(str(e).splitlines() or [repr(e)])[0][:120]}"); print(f"[cupra] FEJL ved model {S.WARNINGS[-1]}"); continue
        print(f"[cupra] {slug}: {len(variants)} udstyrsvarianter: {variants}")
        before = len(out)
        for v in variants:
            try:
                n = await scrape_configurator(page, f"{BASE}/online-privatleasing/{slug}/{v}/konfigurator/", out)
                print(f"[cupra] {slug}/{v}: {n} tilbud")
            except Exception as e:
                S.WARNINGS.append(f"{slug}/{v}: {(str(e).splitlines() or [repr(e)])[0][:120]}"); print(f"[cupra] FEJL ved {S.WARNINGS[-1]}")
        # vejledende nypris fra modellens prisside (ligger på cupra.dk, ikke cupradanmark.dk)
        price_url = f"{PRICE_BASE}/{slug.removeprefix('cupra-')}/"
        try:
            await goto(page, price_url)
            await page.wait_for_selector(".sf-card-auto-pricing-details-item", timeout=20000)
            cards = await page.evaluate(PRICE_CARDS_JS)
            print(f"[cupra] {slug}: {len(cards)} vejledende priser fundet på {price_url}"
                  f" (overskrifter: {sorted({c['heading'] for c in cards if c['heading']})})")
            missing = match_prices(out[before:], cards)
        except Exception as e:
            print(f"[cupra] {slug}: ingen priser fundet på {price_url} ({(str(e).splitlines() or [repr(e)])[0][:80]})")
            missing = sorted({f"{r['model']} {r['variant']}" for r in out[before:]})
        if missing:
            print(f"[cupra] {slug}: nypris mangler for {missing} - læg dem i new_prices.yaml")
    if not out:
        raise RuntimeError("ingen leasingtilbud fundet" + (f" ({'; '.join(S.WARNINGS)})" if S.WARNINGS else ""))
    return out
