# Vintage Wardrobe Watcher v0.8 – Windows / PyCharm

## Install
Open the folder in PyCharm. In the PyCharm terminal with the project interpreter active:

```powershell
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Streamlit normally opens http://localhost:8501 in your browser. Press Ctrl+C in the terminal to stop it.

Copy `.env.example` to `.env` and fill in your eBay keys and/or Tradera keys, plus `DEEPSEEK_API_KEY` if you want measurements read from listing photos. Never share `.env`.

## Searching eBay and Tradera, and reading measurements

```powershell
python watcher.py                                   # search eBay and Tradera, then write report.html
python watcher.py --source tradera                  # search only Tradera (or --source ebay)
python watcher.py --only W044 --limit-per-query 20  # search only some targets (IDs or categories such as Knitwear)
python watcher.py --analyze-images                  # search, then read measurements from new listings
python watcher.py --report-only --analyze-images    # read measurements only, no new search
python watcher.py --report-only --text-check        # only the free text check, no DeepSeek
```

### Text check before DeepSeek

Before every `--analyze-images` run (or alone with `--text-check`), the app fetches each new listing once from eBay or Tradera (free API calls, no DeepSeek) and reads the seller's own measurements from the description and item specifics (`text_measure.py`). Only a measurement name with an explicit unit on the same line is read, so size tags and unlabelled numbers never become measurements. The numbers are stored as *Oppgitt av selger – ikke verifisert*, so **Annonser** shows and ranks them right away. Each listing then gets a place in the DeepSeek queue (`triage.py`):

**Trousers and shorts** have their own names: waist, front and back rise, inseam, seat, thigh and leg opening, also in Scandinavian and German and partly in French and Italian. A waist up to 62 cm is read as flat and one from 66 cm as all the way round (halved); in between it is only read when the seller says it is flat (*einfach*, *across* ...). A number called a size or tag, and eBay's *Waist Size* and *Inside Leg* fields, are labels and not read. Only a clearly flat waist can set trousers aside for good, and not when the text mentions letting out or elastic; everything else only changes the order. A front rise up to 6 cm too short stays a *maybe*, since sellers often measure it to the end of the fly. To read listings checked before this was added, run `python watcher.py --report-only --only Trousers --restore-text-readings` once: it uses the stored texts, makes no API calls and rejects nothing.

1. ✅ **Yes:** every key measurement is stated and inside your ranges under Mine mål. These go first.
2. ❔ **Maybe:** no measurements, only some, or a value just outside that a tailor could fix. Partial evidence goes first, then the listings by how often their size label (46R, XL, EU 54 …) has fitted you. That is learned from listings in your own database whose width is known, per site, since Tradera uses EU sizes; no sizes are written into the code. Wardrobe targets are taken in turn, so one big target can't use the whole budget.
3. ⛔ **No:** a key measurement the seller states is clearly outside your range. Not sent to DeepSeek unless you add `--include-text-no`. Nothing is rejected or hidden: the seller can be wrong, and a value you have checked yourself always wins.
4. 🚫 **Gone:** eBay no longer returns the listing (sold or ended). Not sent to DeepSeek.

**Preferred cloth goes first.** Among listings that are otherwise equal, those whose title or seller text names a cloth you prefer (melton, kersey, 32 oz, navy issue by default) come first in the DeepSeek queue and in **Annonser**, with a 🧵 note. It is the seller's word, not proof of the cloth. Edit the words under **⚙️ Søkefiltre → Stoff som flyttes opp**. Run `python peacoat.py --apply` again after an update to add new default search terms (melton, kersey) to an installed PC001; your own terms are kept.

**Loud patterns go last.** Listings whose title names a loud pattern or colour (check, plaid, tartan, houndstooth, windowpane, Fair Isle, argyle, multicolour, rutig, överruta …; subtle weaves like herringbone and pinstripe are not on the list) come after every plain listing in the DeepSeek queue, and after plain listings with the same rank in **Annonser**, with a 🎨 note saying why. They are never hidden. Edit the words under **⚙️ Søkefiltre → Mønstre som flyttes ned**; your list is kept locally in `style_preferences.json`. Only titles are read, so a loud garment with a neutral title still gets through.

**What is checked first** (`title_size.py`): titles that show your size come first, read from your body measurements (W42 or 42x32 trousers, a 46R or EU 58 jacket, an XL jumper), then titles with no size, then titles with another size; within each, sellers in Europe first (cheaper shipping). The terminal shows how many of each the run checks. A title never rejects a listing: vintage labels are unreliable, so another size only means later. On a copy of a real database with 82,690 listings waiting, a day's 4,500 checks all went to titles showing the right size, 2,787 of them from Europe.

**The photo analysis never reads an eBay thumbnail alone.** It fetches the full listing first. If eBay refuses (429: the day's calls are used) the analysis stops; if the listing can't be fetched for another reason it stays in the queue; without eBay access at all, eBay listings wait. Only a listing that has ended (eBay 404) is read from the photos stored before, and it's then marked as ended so it isn't fetched again. Analyses saved without the full eBay listing (before this rule) are queued once more.

### Saving eBay calls: wrong sizes set aside, budget shared

eBay allows 5,000 calls a day. Three rules keep them for listings worth reading:

- **Wrong size, never fetched.** With body measurements under **Mine mål**, a title that shows *only* sizes clearly far from yours ("extra small" when you wear L, a 46R jacket when you wear 38–40, W40 trousers when you wear W32–34) is not stored by the search, and stored listings not measured yet with such a title are marked rejected at the start of every run (`title_size.rejecter`). Unclear words are not read as sizes ("small check", "1940s", "30 inch length", "waist 42 cm"), one size near yours anywhere in the title keeps the listing, a title with no size is kept, and letters one step off are kept (vintage runs small). The gaps (`letter_gap` 2 steps, `inch_gap` 3 inches, `eu_gap` 4 European sizes) can be changed with a `"size_reject"` object in `search_filters.json`, for example `"size_reject": {"inch_gap": 4}`, or `{"enabled": false}`.
- **Read once, then set aside for good.** The text check fetches each listing once. Afterwards a listing is marked rejected when its *Size* field shows only a size clearly far from yours and the text states no measurement, or when a measurement the seller states explicitly (name and unit) misses your range by more than a tailor can alter and more than a seller's tape is usually off. A rejected listing is never text-checked, analysed, stored or matched again when a search finds it; the note in **Annonser** says why, and you can undo it there. Listings you have saved or reviewed are never touched. `--keep-wrong-sizes` turns all of this off for a run. This is a deliberate exception to "seller numbers only change priority": reading such listings every day only to discard them costs calls.
- **Budget shared.** When a run also reads listings (`--text-check`, `--fill-to`, `--analyze-images`), the searches may use only `--search-share` (default 0.3) of `--max-ebay-calls`; the search stops there and the rest goes to the text check, keeping enough for the DeepSeek checks (`--fill-checks` or `--analyze-limit`). The backlog (listings found before this run) is read before the listings this run found. `--search-share 1` removes the cap. The search passes run Europe first (UK, EU countries, other eBay sites, worldwide), so a small share can leave the worldwide pass for a later run.

`--text-check-limit` caps how many listings are checked per run; by default it is what the eBay budget leaves (500 without a budget). A network error is not treated as an ended listing (it is checked again next run), and eBay's "slow down" answer (429) stops the check until the next run. On a copy of a real database with 1,015 analysed listings, `python eval/triage_benchmark.py` found that the first 80 analyses in the new order reach 19 of the 31 fits (5–6 in newest-first order), 264 listings (26%) would not have been sent, and none of those 264 was a fit. Most sellers give measurements only in photos, so most listings stay *maybe*; the size label ordering is what helps there.

With `--analyze-images`, each listing found for a jacket, coat, trousers, knitwear or shirt is read once by DeepSeek:

- The app fetches the full listing from eBay or Tradera: every photo at full size, the description and the item specifics.
- DeepSeek reads the measurements for that type of garment (for example pit to pit, shoulders, sleeve and back length for a jacket), from the tape photos and the text. For each one it says which photo it came from, whether it was measured flat or all the way round, and how sure it is.
- DeepSeek also says, for each photo reading, whether both ends of the tape and the scale are clearly visible. Readings where they aren't are marked uncertain. Set `STRICT_PHOTO_EVIDENCE=1` in `.env` to drop them instead.
- The app converts everything to cm, with widths stored flat, and shows it on the listing in **Annonser**, next to the photos, with where it came from: *AI-estimat* (read from a photo) or *Oppgitt av selger* (from the text). Neither is verified, and uncertain readings are marked so you know which photo to check.
- In the same request DeepSeek reads the fabric composition: from care and composition labels in the photos, and from the item specifics and description ("Material: Polyester"). Only the outer fabric counts; a polyester lining is fine. Each listing gets one of 🟢 *Naturfiber*, 🟡 *Med viskose e.l.*, 🔴 *Syntetisk* (any polyester, nylon, acrylic, elastane … in the outer fabric) or ⚪ *Stoff ukjent – sjekk lappen*. **Annonser** hides synthetic listings by default; change the *Stoff* filter to see them.
- The seller's description and item specifics are saved with the analysis; **Vis selgerens beskrivelse** on the listing shows them.

Each run analyses at most 100 listings, in the text-check order above (`--analyze-limit 200` to change it). Listings already analysed are not sent again (except once more for the fabric, if they were analysed before fabric reading was added), rejected listings are skipped (and never read again, see above), and accessories, shoes and basics are left out because they are bought by size. A failed analysis is shown in the app and retried on the next run, up to 3 times. A wrong key or an empty DeepSeek balance stops the analysis with a message.

### Fill each target to 10 checked finds (`--fill-to`)

```
python watcher.py --only W005,W006 --fill-to          # search, text check, then DeepSeek until 10 finds per target
python watcher.py --report-only --fill-to 12 --fill-checks 40
```

Instead of a fixed `--analyze-limit`, `--fill-to N` (default 10, at most 15) works per wardrobe target in rounds (`fill.py`): it counts the target's *finds*, sends as many of its next best candidates to DeepSeek as it still lacks (text-check *yes* first, then *maybe*), counts again, and stops when the target has N finds or no candidates left. A find is a listing DeepSeek has read (or you have measured yourself) whose key measurements are all read and where every read measurement is inside your range under **Mine mål** or within what a tailor can usually alter. A measurement that can't be altered (shoulders, back length, knitwear) that is even slightly outside never counts: fewer finds rather than ones that are too short. Finds are discovery results, not verified fit, and nothing is rejected.

Caps: `--fill-checks` (default 60 DeepSeek checks per run, all targets) and `--fill-checks-per-target` (default 20), plus the eBay call budget (`--max-ebay-calls`, one full-listing call per check). The run prints, per target, how many finds it has, how many were just outside, how many were checked, and why it stopped. A failed listing is not retried in the same run; text-check *no* listings are only used with `--include-text-no`.

`--only` narrows a search to some wardrobe targets, by ID (`W044`) or by category (`Knitwear`), comma-separated. A category searches the targets in it that you still want; a target named by ID is searched even if you already own enough of it, so you can look for one more without changing the plan.

Blazer and sport coat searches also bring back coats. Before a result is stored under a jacket target, its title is checked (`garment_route.py`): duffle coats go to the duffle target, trench coats and raincoats to the raincoat target, overcoats to the overcoat target and waxed jackets to the waxed jacket target. Other outerwear (parkas, pea coats, field and utility jackets, cardigans, Swedish *jacka* and *kappa*) is left out unless the title also says blazer, sport coat or *kavaj*. Listings stored before this was added were sorted the same way once; those with no coat target were marked rejected. **Annonser** can be filtered by wardrobe target, and each listing shows which target it belongs to.

Each listing also stores the seller's country (eBay's item location; Tradera is Sweden). **Annonser** shows it on every listing (✈️ marks countries outside Europe, where shipping to Norway is dearest) and can show only listings sent from Europe, the UK included, or only those from outside it. eBay listings stored before this get their country the next time a search finds them.

## Brand blacklist

`brands.json` lists brands, keywords and fabric rules for the wardrobe. So far the app uses one part of it: `excluded_brands.hard`, brands known for synthetic fabric or low quality (Primark, Zara, H&M …). Their listings are never sent to DeepSeek:

- **Search:** an eBay or Tradera result whose title names one of these brands is not stored. The search counts show how many were stopped (`excluded_brand`).
- **Before the analysis:** the full eBay listing's Brand field is checked too, so a listing that doesn't name the brand in its title is stopped before DeepSeek reads it.
- **Stored listings** whose title names a blacklisted brand are marked rejected at the start of each run, with the note *Merke på svartelista: …*. A brand you add to the list therefore also clears old listings. Listings you have saved or marked purchased are left alone and analysed as before.

Brands are matched as whole words, with case, accents, punctuation and *&*/*and* ignored. A brand named only as a comparison (*Zara style*, *not Primark*, *like Zara*; the patterns are under `matching.style_patterns`) doesn't count. Brands whose name is an ordinary word (`brand_field_only`, such as *New Look*) are matched only against the Brand field. Edit the list in `brands.json`; a missing file stops nothing. Tiers, penalties and keywords in the file are not used yet.

## Heritage knitwear discovery (optional)

Close the app before adding the local target:

```powershell
python heritage_knitwear.py                   # preview the new search target
python heritage_knitwear.py --apply           # append HK001; existing plan and settings unchanged
python watcher.py --only HK001 --source ebay --limit-per-query 20 --analyze-images --analyze-limit 30
python peacoat.py                             # preview the pea coat target
python peacoat.py --apply                     # append PC001 (pea coat) the same way
python ulster.py --apply                      # append UL001 (wool overcoat with an ulster collar)
python summer.py --apply                      # append SP001, SS001, SB001, SH001, SJ001 (spring and summer clothes)
python ralph_lauren.py --apply                # append RL001 (vintage Ralph Lauren sport coats) the same way
python inverallan.py --apply                  # append IV001 (Inverallan cardigans) and a W044 search term
python winter_accessories.py --apply          # append BN001 (beanie), more hat/scarf/glove terms
python watcher.py --only BN001,W026,W028,W029,W030,W031 --source ebay
```

For subsequent monitoring runs, add `--newly-listed` to the same command (eBay's Browse API sorts by item origin date). The HK001 defaults include William Lockie camelhair and camel hair searches. If HK001 was installed before those terms were added, append both terms to its existing local search_terms rather than replacing the target. Initial searches retain Best Match; periodically repeat a Best Match search for older unsold stock. Analysis now also reports elapsed seconds and queued listings.

`peacoat.py` works the same way for a pea coat target, PC001 (Outerwear, judged by your coat ranges), with its own `wardrobe.json.before-peacoat.bak`. Once it is in the plan, pea coats that a blazer search finds are moved to it instead of being left out as outerwear, and Tradera uses its Swedish words from `tradera.json`. Without it nothing changes.

`ulster.py` adds UL001 (Outerwear, judged by your coat ranges): a heavy wool overcoat with an ulster collar, searched on eBay UK, Germany, France and Italy and on Tradera. A title must say ulster (ulstermantel, ulsterrock) and name a coat, and none of the excluded words (women's and children's clothes, Ulster Rugby merchandise), so an "Ulster" tweed jacket is left out. With `"collect_stored": true`, overcoats already stored that say ulster are added to UL001 on the next run, including `--report-only`, and also stay under the overcoat target. Ulster coats that a blazer search finds go to UL001. The trade-off: a coat with an ulster collar whose title doesn't say ulster is not found; check the collar in the photos. Backup: `wardrobe.json.before-ulster.bak`.

`inverallan.py` adds IV001 (Knitwear, judged by your knitwear ranges): hand-knitted aran cardigans from Inverallan, searched on eBay UK, Germany, France and Italy and on Tradera. A title must say Inverallan (or the misspelling Inverallen), and women's and children's clothes and accessories are left out. The shawl-collar cardigan target W044 also gets an Inverallan search term if it is in your plan. With `"collect_stored": true`, Inverallan knitwear already stored is added to IV001 on the next run and also stays where it was. These cardigans are thick outer layers, so a knitwear range meant for fine pullovers may be too narrow. Backup: `wardrobe.json.before-inverallan.bak`.

`summer.py` adds five spring and summer targets: SP001 knitted cotton or linen polo shirts (judged by your knitwear ranges), SS001 linen, oxford, seersucker and madras shirts, SB001 linen and light cotton trousers, SH001 shorts and SJ001 light blazers. A title must name both the garment and the cloth (or, for the polos, a knitwear maker), and titles that name a synthetic fibre are left out, so a polo whose title only says "polo shirt" is not found. A trouser target whose name says shorts has the garment type *Shorts*: set the waist and the inside leg under **Mine mål → Shorts**, or shorts are never counted as finds. Backup: `wardrobe.json.before-summer.bak`.

`winter_accessories.py` adds a knitted beanie / watch cap target, BN001 (Accessories), with required title words (beanie, watch cap, mössa, Mütze, bonnet, berretto...) so scarves and caps from the same search are left out, plus Swedish, German, French and Italian terms. It also appends default search terms to the hat (W026), scarf (W028, W029) and glove (W030, W031) targets you already have, keeping your own terms; a target you removed is not added back and a paused one stays paused (both are printed). Backup: `wardrobe.json.before-accessories.bak`. BN001 looks for warm black wool or cotton beanies first; the scarf target W028 for long black, navy or purple cashmere and lambswool scarves first. Hats, beanies and gloves are bought by size, so they are searched and listed but not measured from photos; check head and hand size against the listing yourself.

**Scarves are judged by length.** An accessory target whose name says scarf (or skjerf, halsduk) has the garment type *Skjerf*: the text check reads the seller's stated length (100-300 cm), DeepSeek reads it from the text and photos, and filling to 10 finds works as for clothes. Set a lower limit under **Mine mål → Skjerf → Lengde** (for example the length of a scarf that is long enough to wrap twice) and leave the upper limit empty. A scarf can't be lengthened, so one just under the limit is not counted. A stated length that may include the fringes is kept with low confidence and never counts for or against a listing.

**Required title words.** eBay's search also matches the seller's item details ("Style: Pea Coat"), so a pea coat search can bring back overcoats, fleeces and women's coats. A wardrobe target can therefore list words of which one must be in the title (`"require_title_words"` in `wardrobe.json`; whole words, any case). PC001 has pea coat, peacoat, pea jacket, P-coat, pea, reefer, caban, sjömansjacka and 740N; `python peacoat.py --apply` adds the list to an installed PC001 and keeps it if you have edited it. A result without one of the words is moved to another coat target in the plan when its title names one (overcoat, trench), and otherwise left out. Listings already stored are sorted the same way on every run; those left over are marked rejected with a note, unless you have reviewed them. The trade-off: a real pea coat whose title only says "navy double breasted wool coat" is left out too.

`ralph_lauren.py` adds RL001 (Tailoring, judged by your jacket ranges): Ralph Lauren sport coats in corduroy, tweed, flannel and similar cloth. A title must name the brand, a tailored jacket and one of the cloths (`"require_title_groups"`: one word from every list), and none of `"exclude_title_words"`: women's and children's clothes, and the department-store lines Lauren Ralph Lauren, Ralph by Ralph Lauren and Chaps. Remove words from that list to let a line in. With `"collect_stored": true`, listings already found by other jacket searches are added to RL001 on the next run, including `--report-only`, and also stay where they were. "Vintage" is only a search word: a listing's era stays unknown unless its label shows it.

To pause a target, such as the waxed jacket, untick *Aktivt søk* under **Garderobe**: a category search then skips it, and waxed jackets found by blazer searches are left out.

The installer creates a local `wardrobe.json.before-heritage.bak` (a later reinstall gets `-2`, `-3` and so on; no backup is overwritten) and does not replace any existing targets. Adjust the wanted quantity or disable the new target under **Garderobe**. The 20 brand/garment queries deliberately omit unreliable size and vintage filters; they do not prove the garment is fine-gauge or British-made. For Tradera, add Swedish terms in your local `tradera.json` if desired. The new target is broad and may overlap existing knitwear targets; avoid counting the same garment twice in the plan.

With `--only`, the analysis queue is now restricted to matching wardrobe targets (including report-only runs), and skips purchased/rejected listings. Knitwear-only runs use heritage brand/fibre title hints from the existing brands.json as a tiebreaker within the text-check order (cashmere, merino, Geelong, lambswool and camel hair count; "pure new wool" does not, since it says nothing about fineness; an edited brands.json is picked up without a restart). `--source` selects the search provider, not the analysis provider. The analysis limit still caps the number of attempted listings, not individual image requests.

**Annonser** defaults to candidates not yet purchased/rejected and sorts promising seller-stated dimensions ahead of unknown listings, with heritage title hints as a tiebreaker for knitwear. This ranking is NOT a verified fit verdict or proof of origin, material or quality; the existing traffic lights are unchanged. Low-confidence and AI-only readings do not downrank a listing. Old listings remain in the archive; check availability on the marketplace before buying.

## Dream search by cloth producer (✨ Drømmesøk)

Window-shopping, kept apart from the wardrobe plan. Pick one or more producers (Loro Piana, Fox Brothers, Kiton ...),
and optionally a garment, and the tab shows matching listings as a picture wall. It first looks through the listings
already in your database, titles and seller text, which costs nothing. **Hent flere fra eBay** asks eBay for the
producers you picked, one API call each, and stores the finds as `✨ Drømmesøk` in the archive. They are never
text-checked or sent to DeepSeek. Sizes are shown regardless unless you turn on *Skjul tydelig feil størrelse*.

The producers are in `luxury_mills.json`; add your own there. The three levels are a judgement, not a measurement, and
the exchange rates in the file are rough and only used for sorting. A seller naming a producer proves neither the cloth
nor that the garment is genuine.

## Tradera

Tradera is searched as well when `TRADERA_APP_ID` and `TRADERA_APP_KEY` are in `.env`. Both are free: make a developer account at https://api.tradera.com/register and create an application there. Tradera allows 10,000 calls a day per method, which is far more than one run uses.

- **Search words** are Swedish and live in `tradera.json`, per wardrobe ID (for example `"W005": ["harris tweed kavaj", "tweedkavaj herr"]`). A wardrobe target without Swedish words is searched with its English words from `wardrobe.json`. When you add a target to the plan, add Swedish words for it here too.
- **Categories:** clothes are searched in *Herrkläder* (302074); shoes, accessories and basics in all categories. Change this under `categories` in `tradera.json`.
- **Prices** are in SEK. Auctions show the current bid, or the next bid if nobody has bid yet. The search filters under **⚙️ Søkefiltre** apply too, but a price limit in GBP doesn't stop SEK listings.
- **Shipping:** Tradera's API only gives the price within Sweden, and a seller can choose to ship only within Sweden. The app doesn't show a shipping price for Tradera listings, so check on the listing that the seller ships to Norway and what it costs. Norwegian import VAT and the carrier's customs handling fee can come on top.
- Tradera listings are analysed by DeepSeek like eBay listings, with Swedish measurement words (axelbredd, ärmlängd, midja, grenhöjd, innerbenslängd …) explained in the prompt.
- Tradera links work in **➕ Legg til annonse** and in `test_one.py`.

Tradera's REST API is still in beta, and its search reply isn't fully documented, so try it once with your keys before the first full run:

```powershell
python tradera.py "harris tweed kavaj"                                   # 5 results in Herrkläder and in all categories
python tradera.py https://www.tradera.com/item/1640/654970712/gant-ullkavaj   # one listing, as the app will store it
```

If it prints *unexpected search reply*, the field names it lists show what Tradera sent, and the parsing in `tradera.py` needs updating to match.

## A Swedish address

If you can receive parcels in Sweden (a pickup point, parcel locker or parcel holding service), set `SWEDISH_PICKUP=1` in `.env`. Then:

- **eBay** is searched a second time for sellers who ship to Sweden, on eBay Germany by default (`EBAY_SWEDEN_MARKETPLACE_ID`, for example `EBAY_NL` or `EBAY_FR`). That finds EU sellers who don't ship to Norway. Their prices are in that site's currency, and the shipping shown is to Sweden. A listing that also ships to Norway stays a Norway listing, with its Norwegian price and shipping.
- **Tradera** listings count as going to your Swedish address, so sellers who only ship within Sweden are fine. The Swedish shipping price is looked up from each new listing's full page, up to 200 per run (`--tradera-shipping-limit`); the rest follow on later runs.
- In **🔎 Annonser**, these listings are marked 📦 **Til Sverige-adressen**, and the *Levering* filter shows only them, or only listings that ship to Norway.

Search words are the same English ones as for eBay UK. Brand names (Barbour, Harris Tweed, Tricker's) work on every eBay site; add German words to `search_terms` in `wardrobe.json` if you want more from eBay Germany.

## Traffic light

Under **📐 Mine mål**, each type of garment (jackets, coats, waistcoats, trousers, shorts, knitwear, shirts) has a range per measurement. By default the ranges come from your body measurements further down the tab, plus ease for that garment (`EASE` in `body.py`), and they follow along when a body measurement changes. Type in another range (flat, in cm, for example 1–2 cm either side of a garment that fits you) to use that instead, or empty both fields to not judge that measurement. The length of coats and waistcoats, the inseam of shorts, leg openings, scarves and the shoulders of knitwear are not derived: set them yourself if you care about them.

Further down the same tab, **Kroppsmål fra skredderen** stores body measurements from a tailor (chest, waist, rise, inseam and so on, circumferences all the way round). They are saved only in your local `wardrobe.sqlite3`, never in this public repository, and are the basis for the ranges above: a listing is never compared with a body measurement directly, only with the body measurement plus ease. The table shows each circumference halved as *flatt, uten vidde*, the body's own flat width, which a garment's flat width must exceed. Only new or changed values take the source and date you enter.

Once body measurements are saved, the search also uses them to find listings in your size (`size_search.py`). For trousers, jackets, suits, coats and waistcoats, each search term is run with two neighbouring label sizes added: inch sizes on eBay ("grey flannel trousers 42") and European sizes on Tradera ("flanellbyxor 60"). Trousers use the trouser waist (inches = waist / 2.54, European = waist / 2 + 6); the others use the chest (inches = chest / 2.54, European = chest / 2). These are loose rules of thumb for finding listings only: a size label never becomes a measurement or changes the traffic light. Sleeves on coats, shirts and knitwear are only judged when they look like long sleeves measured from the shoulder seam, and never set a listing aside for good. The plain search terms still run after the sized ones, so listings without a size in the text aren't lost. The terminal shows which size words were used; turn them off with `--no-size-words`.

**Short and stout sizes.** The German *untersetzt* sizes (and the Swedish D sizes) are cut for a full chest and waist on a normal shoulder, about 3–4 cm shorter in the back. The untersetzt size is the European size halved (54 → 27) and the D size twice it (54 → D108). Jackets, coats and waistcoats are searched with one size below and the two matching your European sizes (EU 54/56 → untersetzt 26/27/28 on eBay Germany, where `ebay_sites.json` has `"short_sizes": true`, and D104/D108/D112 on Tradera). Titles that show one of them ("Gr. 27", "28 untersetzt", "D108") count as your size in the text check order and are never rejected as the wrong size. Check the back length: these jackets are shorter.

### Europe first and the eBay call budget

eBay is searched in passes by where the item is: every search term among **UK sellers first**, then **sellers in Germany, France, Italy, the Netherlands, Spain and Ireland** one country at a time (`--eu-countries`), then **eBay Germany, France and Italy** with local-language terms, each for its own country's sellers, then **worldwide** (`--regions gb,eu,sites,world`, the default). eBay translates foreign titles on its UK site, so the English terms find German or Italian sellers too. Shipping from the UK and the EU to Norway is usually cheaper and quicker, and if the run's budget runs out, it has gone to Europe first. `--regions gb,eu` skips the worldwide pass.

The other European sites are in `ebay_sites.json`: per site the eBay marketplace, local search terms per wardrobe ID (a target without terms isn't searched there), local words that mark women's and children's clothes (`exclude_title_terms`, added to `search_filters.json`'s) and local words a target that requires English title words also accepts (`require_title_words`, e.g. *Colani* and *Cabanjacke* for the pea coat). European size words are added as on Tradera. The coat routing (`garment_route.py`) and the free text check (`text_measure.py`: *Achsel zu Achsel*, *Schulterbreite*, *Ärmellänge*, *épaules*, *manches*, *spalle*, *manica* and so on) also read German, French and Italian. Dutch sellers mostly use Marktplaats rather than eBay, so eBay NL isn't included; add a site to the file to search another one. Each pass gets its own `--limit-per-query`, so a pass finds up to that many listings per term. Only eBay's single-country filter (`itemLocationCountry`) is used: its region filter is documented for the EU on the European sites, but a live check in December 2026 showed it ignored (EUROPEAN_UNION returned only US sellers, CONTINENTAL_EUROPE mostly Asian ones), while the country filter returned 100 of 100 sellers from the country asked for. A filter a site refuses is skipped with a message.

eBay allows 5,000 Browse API calls a day by default, shared by the search and the text check. `--max-ebay-calls` (default 4500) caps one run: the search stops cleanly when it's used, keeping everything found so far, and the text check and analysis only get what's left. A 429 from eBay also stops the eBay search for that run. At the end the terminal shows what was found per category (seen, new, sent from Europe) and how many eBay calls were used.

A large run over the whole plan:

```
python watcher.py --text-check --limit-per-query 1000
```

With six EU countries and the other European sites, a full run is about 2,100 eBay search terms (about 230 per eBay UK pass and per EU country, about 100 per other site). Each term costs one call per 200 results, so most cost one or two; at `--limit-per-query 1000` a very broad plan can reach the budget, and then the worldwide pass, which runs last, is what gets cut. Use `--limit-per-query 600` to leave more of the day's calls for the text check. Tradera has its own limit (10,000 a day). Run it again the next day to text-check the rest and pick up new listings.

Each listing in **🔎 Annonser** then gets a colour, with the reason:

- 🟢 **Passer**: every judged measurement is inside your range, and the key ones are known (for example pit to pit and shoulders for jackets, waist and front rise for trousers).
- 🟡 **Kanskje**: something a tailor can usually fix (a waist that can be taken in, sleeves that can be shortened), a measurement just outside your range, a key measurement missing, or an uncertain reading to check in the photo.
- 🔴 **Passer ikke**: a measurement clearly outside your range that can't be fixed, such as shoulders, rise or knitwear.
- ⚪ **Ukjent**: not analysed yet, no measurements shown, no targets set, bought by size, or measurements you haven't checked yet.

Only measurements you have checked yourself count. Under each listing, open **✔️ Kontroller mål**, compare each number with the photo or the text, and tick *Kontrollert* for the ones that are right. Correct a wrong number, empty a field to remove a wrong reading, or fill in a measurement the analysis missed; corrected and new numbers are saved as checked. Until then the listing stays ⚪, but the reason shows what it would get (for example *foreløpig 🟢*), so you can see which listings are worth checking. Checked measurements are kept if the listing is analysed again.

Red listings are hidden by default; choose them in the Trafikklys filter to see them, and sort by *Beste treff først* to see green first. An uncertain reading never makes a listing red. The rules of thumb for what can be altered, and by how much, are in `fit.py`.

To try the reading on a single listing or photo without saving anything:

```powershell
python test_one.py https://www.ebay.co.uk/itm/123456789012 trousers
python test_one.py https://www.tradera.com/item/1640/654970712/gant-ullkavaj jacket
python check.py                                     # how many listings are analysed, latest readings and errors
```

## Checking how good the readings are

The `eval` folder has a benchmark that scores DeepSeek's readings against photos you have measured yourself, and can compare the strict and lenient settings. In a first test on two real listings, a second, blinded look at the same photos could not confirm any of the four readings, so treat them as unverified until the benchmark has been run. See `eval/README.md`.

```powershell
python -m pytest -q tests eval/tests                 # offline tests, no API key needed
```

## Backups

The first time the app or `watcher.py` opens the database each day, a checked copy is saved in `backups/`. The program keeps 14 daily, 8 weekly and 6 monthly copies. Under **📏 Passform og historikk** you can make a copy now, download one, or restore one; the database as it was is saved as a copy first. The copies are on the same disk, so keep an extra one elsewhere now and then (for example in OneDrive).

If a copy can't be made, the app shows a warning and works as before. If the app can't open the database at all, close it and `watcher.py`, then restore from the terminal:

```powershell
python db_backup.py list
python db_backup.py restore wardrobe_20261102_204208_603552.sqlite3
```

## Upgrading
1. Close the program and **back up `wardrobe.sqlite3`**.
2. In PyCharm, **Git → Pull**, then run `python -m pip install -r requirements.txt`.
3. Keep your own `wardrobe.json`, `wardrobe.sqlite3` and `.env`. New tables are added on first start; nothing is removed.
4. From v0.5: coats and outerwear now have their own targets, separate from jackets, because they are worn over a jacket.
5. From v0.6: readings already stored are labelled *Eldre måling* (older reading); new analyses get the new labels.
6. From v0.8: only measurements you have checked under **✔️ Kontroller mål** give a colour, so listings are ⚪ until you check them. Add `TRADERA_APP_ID` and `TRADERA_APP_KEY` to `.env` to search Tradera as well (see `.env.example`). Tradera listings imported in the 🌍 tab before v0.8 get their Tradera item number on the first start, so they merge with the same listing from the search. Auctions now show the opening bid when nobody has bid, and both prices when a listing also has a buy-now price.

From v0.3, the first start also fixes the wardrobe targets of the two seeded pleated trousers (assign them in the garment register), re-keys hand-entered eBay listings to their item number, and moves listing notes to the reviews.

From the first DeepSeek version: its readings were lists of numbers from the tape without saying what was measured, so they are not carried over. Run `python watcher.py --report-only --analyze-images` to read those listings again.

## Features
- Wardrobe plan grouped by main category under **🧥 Garderobe** (Yttertøy, Bukser, Strikk …), in the order set under 🏷️ Gruppeprioritet. Each category opens to a table where owned and wanted counts, priority and search can be edited.
- Wardrobe principles (`principles` in `wardrobe.json`) shown under **🏠 Oversikt**.
- Separate physical-garment register, including fit problems and a wardrobe target you can change.
- Registering a bought garment from its listing (`owned_import.py`): **🧥 Jeg kjøpte denne** on a listing in **🔎 Annonser**, or **📥 Registrer fra annonsen du kjøpte** under Mine faktiske plagg for eBay/Tradera links, eBay item numbers or listing text pasted from the web page. A listing already in the database is used as stored (no API call); another eBay link costs one Browse API call when you press Hent. The wardrobe target, brand, size, photo, fabric and the listing's measurements are filled in for you to check. The same listing is never registered twice, a stored listing is marked purchased, and the plan's owned count can be raised in the same step.
- Manual entry for listings. eBay links, including share links from the eBay app (`ebay.us/…`, `ebay.io/…`), are recognised by item number, so the same listing updates one record and merges with the API record for it. New notes are added under earlier ones with the date.
- Listing reviews with paging (50 per page) that stays on the same page after a review, and possible relisting warnings based on seller + normalized title.
- eBay API search that only returns sellers who ship to `EBAY_SHIP_TO_COUNTRY`, stores the cheapest shipping quote, and keeps auction bid changes out of the price history.
- Tradera API search with Swedish search words per wardrobe target (`tradera.json`).
- Optional Swedish address (`SWEDISH_PICKUP=1`): an extra eBay search for sellers who ship to Sweden, Swedish shipping on Tradera, and a delivery filter.
- Measurements and fabric composition read from listing photos, labels and text by DeepSeek, shown in the app and in `report.html`; synthetic outer fabrics hidden by default.
- Traffic light per listing against your own target ranges, based on measurements you have checked, with filtering and sorting by colour.
- A benchmark and diagnostics for the photo reading in `eval/`.

## Important limitations
- Reading a tape in a photo can go wrong when the photo is blurry, angled or the tape doesn't start at the garment's edge. Check the photo behind the measurements that matter before buying, especially readings marked uncertain.
- The alteration rules in `fit.py` are rules of thumb. What a tailor can do depends on the garment, so treat yellow as "worth a closer look".
- `report.html` shows the readings but not the traffic light; use the app for that.
- Non-eBay links are matched on the exact URL. eBay listings with size or colour variations can still appear twice. Relisting flags are only heuristic.
- `owned_quantity` in the wardrobe plan and the separate garment register are intentionally separate. Importing from a listing offers to raise the plan count; a garment typed in by hand, or deleted again, does not change it, so adjust the plan count yourself then.
- eBay's Browse API usually stops returning a listing once it has sold or ended. Import right after buying, buy from a listing the search already stored, or paste the listing text instead.
- The listing's measurements go into the garment's notes, marked as not measured on the garment. They are never saved as checked measurements. Text is read only where a measurement name and an explicit unit (cm, in, ") stand on the same line; conflicting values, armpit-measured sleeves and values outside flat-garment bounds are left out. On the 950 listing texts in a copy of a real database, 622 of 624 measurements that both this reader and the stored DeepSeek text readings found agreed within 1 cm; the two differences were lengths given twice ("27.5" (27" back)"). Values without a unit are not read, so the reader finds fewer measurements than DeepSeek.
- Shipping is stored, but landed Norwegian costs (VAT, duty, currency) are not calculated yet.
