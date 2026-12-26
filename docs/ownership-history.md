# Ownership history

Code cases and rental units count for whoever owned the property at the time, the way evictions
already do. The dates come from an ownership history file built from state sales records, yearly
assessment rolls and city exports. The file isn't in this repo.

## How it works

- A code case belongs to the owner on the day it was opened.
- A landlord's units are those of every property they owned in the past year, because that is the
  period their cases are counted over. A property they sold counts as it stood on their last day.
- A landlord page lists the cases opened while they owned the property, with its address, and marks
  properties they no longer own "Since sold".
- A property page lists every case at the address and marks the ones from before the owner shown on the
  page "Previous owner". It never names a previous owner.
- A second list on the property page shows the current owner's cases at their other properties, the same
  ones as on their landlord page.
- "Ownership changed around this time" marks a case when the change has no exact date and the case
  could belong to either owner.
- A change that may only be a new name gets no mark until a person decides (see `--same-owner` below).
- Both pages list the past year. "Show older cases" goes back to 2017, when the records start.
  Older cases never count toward a grade.
- Owners who aren't on the site keep their own cases, so nobody else is graded on them.
- Two different names are never joined automatically. Changes that may be a rename are flagged in the
  history for a person to confirm.

## Loading it

1. Back up the database.
2. `python populate_ownership.py ownership-history.csv` prints a preview.
3. Run it again with `--apply`. It creates the `ownership` table if needed and replaces its rows.

Add `--same-owner possible-same-owner.csv` to join renames marked "same" in the `decision` column
and to treat the ones marked "different" as separate owners.
Load it again after an owner refresh, because names are matched to landlord groups at load time, and
update `SITE_OWNERS_AS_OF` in `constants.py`.

The site counts everything for the current owner until the table is loaded, and the pages show only the
past year without marks.
To go back, set `GRADE_BY_OWNER_AT_THE_TIME = False` or empty the table.

## Settings in `constants.py`

- `GRADE_BY_OWNER_AT_THE_TIME`: turns all of this on or off.
- `UNITS_BY_SHARE_OF_YEAR`: count a property owned for part of the year in full (the default), or as
  that share of its units.
- `UNITS_WHEN_NONE_PERMITTED`: `None` gives landlords with no permitted units no grade, and leaves them
  out of the averages. Their page shows their cases and "No permitted units on file". A number grades
  them as if they had that many units. To grade one from another source of units, add the count in
  `utils.get_units_by_group`. Everything else follows from it.
- `SINGLE_CASE_WORST_GRADE`: what a landlord's only eviction or code violation of the year can do.
  `GRADE_C` (the rule) holds them at a B- overall, `GRADE_A` ignores the case, and `None` counts it in full.
