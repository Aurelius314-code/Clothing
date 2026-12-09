# Measurement benchmark

Tools for checking how well DeepSeek reads garment measurements, using the app's own `measure.py`. Nothing here writes to the app's database. Run every command from the project folder (the one with `app.py`); data files and results are kept in this `eval` folder and stay off GitHub.

## Install and run the offline tests

```powershell
python -m pip install -r requirements.txt
python -m pip install -r eval/requirements-eval.txt
python -m pytest -q tests eval/tests
```

The offline tests need no API key. The DeepEval test is skipped if DeepEval isn't installed.

## Collect manually verified examples

Copy `eval/measurement_cases.example.csv` to `eval/measurement_cases.csv`, or let `python eval/prepare_measurement_cases.py` fetch candidate listings (see `FIRST_CANDIDATES.md`). Fill in real images and measurements you have checked yourself. Do not treat DeepSeek's predictions as ground truth.

CSV columns:
- `case_id`: unique identifier
- `garment_type`: `jacket`, `coat`, `waistcoat`, `trousers`, `knitwear` or `shirt` (exactly as in `measure.py`)
- `title`, `description`: listing context
- `photos`: JSON array of image URLs, e.g. `["https://i.ebayimg.com/..."]`
- `expected_measurements`: JSON array of manually verified values, e.g. `[{"name":"pit_to_pit","value_cm":55.9}]`

All expected values are **centimetres**, and widths use the flat convention of `measure.parse_readings`. A blank array means you verified there are no measurable dimensions in that case; do not use it for unlabelled examples.

`python eval/make_measurement_contact_sheets.py` downloads the photos into `eval/measurement_review/` and makes one contact sheet per listing, which makes reading the tapes yourself easier.

## Run the live benchmark

```powershell
python eval/evaluate_measurements.py --dry-run
python eval/evaluate_measurements.py --limit 1
python eval/evaluate_measurements.py
```

The live runner calls the real `measure.read_measurements` and saves detailed output to `eval/measurement_results.json`. These calls use DeepSeek credits, so begin with one case.

### Strict or lenient photo evidence

The app asks DeepSeek to say, for each photo reading, whether both ends of the tape and the scale are clearly visible. `STRICT_PHOTO_EVIDENCE` in `.env` decides what happens to readings where they aren't:

- **lenient** (default): the reading is kept but marked uncertain, so it can't make a listing red.
- **strict**: the reading is dropped.

To find out which works better on your labelled cases, run both and compare:

```powershell
python eval/evaluate_measurements.py --lenient --output eval/results_lenient.json
python eval/evaluate_measurements.py --strict --output eval/results_strict.json
```

## Offline pipeline benchmark

`python eval/pipeline_benchmark.py` runs the search, the analysis queue and the shortlist ranking on frozen synthetic listings in `eval/fixtures/pipeline_fixture.json`. A fake network answers eBay, photo and DeepSeek calls from the fixture, so it costs nothing and never touches `.env`, `wardrobe.json`, the search filters or your database (it uses a temporary one).

```powershell
python eval/pipeline_benchmark.py                        # this checkout
python eval/pipeline_benchmark.py --compare ..\other     # the same fixture on another checkout, e.g. main
python eval/pipeline_benchmark.py --latency model=14 photo=0.2   # calibrate with times from a live run
```

It counts search, item-detail, photo and model calls, images and prompt characters sent, elapsed time (modelled from per-call latencies that are assumptions until calibrated), how the analysis budget is spent, truly fitting listings in the top 10 of the "Beste" ordering, fitting listings pushed below unknown ones, and stored measurement errors (split into flagged-uncertain and unflagged).

It does **not** measure DeepSeek's accuracy: the model replies are part of the fixture. Tokens need a live run. The fixture deliberately includes seller sizes without measurements, circumference measurements, uncertain tape photos and a measurement given without a unit.

First results (8 December 2026, `--analyze-limit 12`, default latencies):

| Scenario | Version | Model calls | Photos | Modelled time | Spent on HK001 | Fitting in top 10 | Unflagged errors |
|---|---|---|---|---|---|---|---|
| search, then analyse | main | 12 | 74 | ~38 s | 12 | 4 of 19 | 1 |
| search, then analyse | PR #15 | 12 | 70 | ~38 s | 12 | 6 of 19 | 1 |
| analysis-only catch-up | main | 12 | 74 | ~36 s | 0 | 4 of 18 | 0 |
| analysis-only catch-up | PR #15 | 12 | 74 | ~36 s | 12 | 7 of 18 | 2 |

PR #15 does not make a run cheaper or faster per listing; it spends the same budget on the target you asked for and ranks seller-stated fits higher. Every unflagged error comes from a measurement given without a unit and read as inches, which step 2 in CLAUDE.md (escalate unknown units) should catch. About 87 % of the modelled worker time is the model call itself; the photos are downloaded one after another inside each worker.

## Other diagnostics

- `python eval/inspect_photo_evidence.py --limit 2` shows which readings the evidence gate would accept or reject, without scoring.
- `python eval/inspect_blind_photos.py --limit 2` re-reads each photo-based measurement in a separate call that sees only that one photo, without the title, the description or the first answer. Two model calls agreeing is not proof of accuracy; it only flags readings for manual review.

## Metrics and limitations

`score()` compares exact measurement keys, missing and extra measurements, and absolute error in cm, using a 1 cm tolerance. A case is fully correct only if its measurement types match exactly and all values fall within tolerance. No second AI judges the results.

This is a **baseline**, not evidence of image-reading accuracy until labelled examples are provided and the live tests have been run. The extractor may skip photos it can't download, and the model's confidence is not calibrated. Keep the cases varied: listings without measurements, blurred tape ends, ambiguous garment types, text and photo disagreeing, and several photos per listing.

In the first live run on the two candidates in `FIRST_CANDIDATES.md`, the full-listing pass reported four measurements, and the blinded second look called all four photos unreadable (see `tests/test_live_observations.py`). The readings should therefore be treated as unverified until this benchmark has been run on labelled cases.

## Text-check benchmark

`python eval/triage_benchmark.py <copy of wardrobe.sqlite3> <wardrobe.json>` replays the DeepSeek queue on listings that have already been analysed, before and after the text check, and prints how many fits each order finds within the first 20/40/80/160/320 analyses and how many fits the text check would have left out. Size labels are learned with two-fold cross-validation. It reads the database read-only, makes no API or model calls, and prints counts only.
