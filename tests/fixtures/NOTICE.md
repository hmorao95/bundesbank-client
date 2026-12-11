# Test fixtures: source and terms

**All fixtures here are synthetic.** They were written by hand on 11 December
2026 in the layout of answers of the Deutsche Bundesbank's SDMX web service
(https://api.statistiken.bundesbank.de/rest), as observed live that day. No
value, title or comment in them is Bundesbank data: exchange rates, names and
texts are made up.

- `dataflows.xml`: a dataflow list in the layout of `metadata/dataflow/BBK`,
  with four dataflows whose names are invented.
- `structure_erx.xml`: a data structure in the layout of
  `metadata/datastructure/BBK/BBK_ERX?references=all` (code lists, concept
  scheme, data structure and dataflow), with a few codes and attributes.
- `data_daily_de.csv`: SDMX-CSV 1.0 as the service sends it without
  `lang=en`: a byte-order mark, `;` between fields, a blank line (`\r\n`)
  after each series. One field holds a quoted `;`.
- `data_monthly_en.csv` and `data_monthly_revised_en.csv`: the same with
  `lang=en` (`,` between fields, English attribute ids), one empty value; the
  revised file changes one value and adds a month.
- `firstlast_en.csv`: the layout of a `firstNObservations=1&lastNObservations=1`
  answer, with one unit multiplier of 6.
- `error_400.json`, `error_404.json`: the service's JSON error documents
  (generic texts of the service, not data).

**Why synthetic.** The Bundesbank's terms of use allow statistics to be
reused with the source quoted, but not modified, metadata included
(https://www.bundesbank.de/en/homepage/user-information/terms-of-use-642972,
"Terms of use regarding the reuse of ESCB statistics"). Trimmed answers would
be modified, so none are committed.

The layout follows the Deutsche Bundesbank's web service (Source: Deutsche
Bundesbank). These files are covered by the MIT License of the code.
