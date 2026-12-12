# Albany business owners matched to NY Department of State records

Generated 2026-12-12. This is read-only research: nothing here was written to a database or the live site.

## Inputs
- `data/tolemi-export1683908475899.csv` (Owner_1..Owner_4)
- `data/albany_owner_groups_with_properties_2023_03_23.csv` (name)
- data.ny.gov Socrata API, queried in batches by name prefix (not the whole dataset):
  - **Active Corporations** `n9v6-gdp6`: entity name, DOS ID, type, filing date, process and registered-agent addresses
  - **All Filings Address** `2tms-hftb`: queried by `corpid_num` for the matched DOS IDs. This dataset has no entity-name column, so names come from Active Corporations.

## Normalization (owners and DOS names)
Names are uppercased. `&` becomes AND, periods and apostrophes are dropped, other punctuation becomes a space, spaces are collapsed and a leading THE is removed. Suffixes are standardized: L L C→LLC, CORPORATION→CORP, COMPANY→CO, INCORPORATED→INC, LIMITED→LTD, LIMITED LIABILITY COMPANY→LLC, LIMITED PARTNERSHIP→LP, L P→LP, L L P→LLP.
An owner counts as a business when its normalized name contains one of these words: LLC INC CORP CO LTD LP LLP PLLC TRUST TR REALTY PROPERTIES PROPERTY HOLDINGS HOLDING ASSOCIATES ASSOC ASSN ASSOCIATION ENTERPRISES PARTNERS PARTNERSHIP MANAGEMENT MGMT GROUP INVESTMENTS INVESTORS VENTURES EQUITIES. This gives 2,855 distinct normalized owner names.

## Files
- `owner-dos-matches.csv`: exact normalized-name matches only, one row per owner × DOS ID. `ambiguous_multiple_dos_ids=Y` means two or more active entities normalize to the same name (only REGENCY REALTY LLC). `process_address_is_shared_agent` and `registered_agent_address_is_shared_agent` mark addresses on the exclusion list. `filed_process_and_agent_addresses_history` lists the service-of-process (SOP) and registered-agent (RA) addresses from All Filings Address, with their filing dates.
- `near-misses.csv`: candidates for owners with **no** exact match. **Do not merge these automatically.** `difference_type` is one of:
  - `suffix_only`: same name, different or missing suffix
  - `abbreviation_only`: differs only by ST/STREET, AVE/AVENUE, ASSOC/ASSOCIATES, MGMT/MANAGEMENT and similar
  - `abbreviation_and_suffix`: both of the above
  - `owner_name_truncated`: the assessor name looks cut off (26 or more characters) and is a prefix of the DOS name
  - `spelling`: RapidFuzz ratio of 90 or more after abbreviation canonicalization

  Every candidate must have exactly the same numbers in its name, so `10 HALL PL` never matches `12 HALL PL`. `similarity` runs from 0 to 100 and there are at most 5 candidates per owner. `review_decision` is left blank for a reviewer.
- `shared-agent-addresses.csv`: building-level process and registered-agent addresses (suite and floor stripped, plus ZIP5) seen on matched entities, with statewide counts of active entities that use the address as process or agent address.
  - `tier=exclude`: 500 or more entities statewide, **or** the addressee is a registered-agent, filing-service, law or CPA firm. **Never use these addresses as evidence that two owners are linked.**
  - `tier=review_not_excluded`: 25 to 499 entities statewide with no agent or law-firm name. Many of these are landlords' or developers' own offices (for example 405 Hudson Ave, 40 The Concourse, 25 Corporate Circle), which *are* legitimate linkage evidence, so they are deliberately not excluded. Check them by hand.
- `scripts/`: the code used, run in this order: `owners.py`, `fetch_corps.py`, `fetch_one.py`, `match.py`, `fetch_filings.py`, `shared.py`, `write.py`. Raw API downloads are not committed.

## Limitations
- Only **active** entities are covered. Dissolved or inactive LLCs cannot match, and that accounts for a share of the unmatched owners.
- Candidate DOS records were fetched by name prefix: the first two words, then the first word alone for unmatched owners. First words with more than 2,500 statewide hits (AMERICAN, CAPITAL, CITY, …) were skipped in the one-word pass. A misspelled first word will not be found.
- An exact name match means the names are the same, not that the entities are proven to be the same. For example, ARROWHEAD ESTATES INC is a foreign corporation with a Rome NY address. Check high-stakes matches against the parcel's owner mailing address.
