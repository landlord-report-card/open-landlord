from datetime import date

DEFAULT_PAGE_SIZE = 50
DEFAULT_PAGE_NUMBER = 1
DEFAULT_SORT_BY = "property_count"
DEFAULT_SORT_DIRECTION = "desc"

SEARCH_DEFAULT_MAX_RESULTS = 100
MAX_PAGE_SIZE = 100

# How long each web process keeps the citywide counts and grades. Working them out takes most of
# a second, and every landlord page needs them. The data only changes when a daily job loads it.
CACHE_SECONDS = 300

GRADE_COLORS = {
  'A': "2cba00",
  'B': "2cba00",
  'C': "ffa700",
  'D': "ffa700",
  'F': "ff0000",
}

GRADE_A = {"grade":"A", "value":4, "color":GRADE_COLORS["A"]}
GRADE_B = {"grade":"B", "value":3, "color":GRADE_COLORS["B"]}
GRADE_C = {"grade":"C", "value":2, "color":GRADE_COLORS["C"]}
GRADE_D = {"grade":"D", "value":1, "color":GRADE_COLORS["D"]}
GRADE_F = {"grade":"F", "value":0, "color":GRADE_COLORS["F"]}


# Every letter grade the site gives, best first. A and F have no plus or minus.
GRADES_BEST_TO_WORST = ["A", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-", "F"]


GRADE_COMPONENTS = [
    "code_violations",
    "evictions",
]

STATS_TO_SCALE = GRADE_COMPONENTS

CODE_VIOLATIONS_TYPE = 'CODE ENFORCEMENT'
UNSAFE_UNFIT_TYPE = 'UNSAFE & UNFIT'
ROP_TYPE = 'ROP'
ROP_CLOSED_STATUS = 'Closed'
ROP_NO_LONGER_RENTAL_STATUS = 'No Longer Rental'
# A permit lasts 24 months from the date it was issued.
ROP_VALID_DAYS = 730
# When a property's last permit runs out, its unit count still holds for this long, marked "permit
# expired", so a landlord can't lose a bad grade by not renewing (David, December 25, 2026). It holds
# only for whoever owned the property when the permit ran out, and not after No Longer Rental.
ROP_GRACE_DAYS = 365

# Several issued permits at one building address can be renewals of each other, or permits
# for different units (101 S Pearl St has one permit per floor or wing). True adds up permits
# that name different units. False counts only the latest permit for each address.
ADD_PERMITS_FOR_OTHER_UNITS = True
# Two addresses on one parcel with the same count and building size, at least this large,
# are one building filed twice.
SAME_BUILDING_MIN_UNITS = 20

# Unit counts a person read from the city's permit site because the rules can't read them, by parcel
# (David approved these December 25, 2026). Each holds until the city issues a permit after "checked"
# whose units can be read, and never past "until". Recheck them every quarter.
UNIT_CORRECTIONS = {
    # Permit RCODE24-268684 lists 223 units by address. It ran out December 3, 2026, and the renewal,
    # RCODE26-291079, is open with violations. The permits still on file are old ones with no unit list.
    # Like any other expired permit, its count holds for a year (ROP_GRACE_DAYS).
    "64.27-2-45": {"units": 223, "checked": date(2026, 12, 25), "until": date(2027, 12, 3)},  # 107 Lincoln Ave, DV Apartments
    "64.28-1-18": {"units": 9, "checked": date(2026, 12, 25)},  # 718 Central Ave, RCODE25-271788
    "65.37-2-8": {"units": 4, "checked": date(2026, 12, 25)},  # 523 Central Ave, RCODE25-275035
    # Four permits under slightly different addresses add up to 86, but the building has 81 units.
    "65.16-3-16.1": {"units": 81, "checked": date(2026, 12, 25)},  # 425 N Pearl St
}

# Total rental units of landlords who have no city permits to count, by landlord group (David,
# December 25, 2026). It replaces whatever the permits say, so nothing is counted twice. "source" is
# shown on the landlord's page. "public_housing" owners don't need city rental permits
# (David, December 25, 2026), so their property pages don't treat a missing one as a problem. Recheck the count once a year.
UNITS_FROM_OTHER_SOURCES = {
    # Albany Housing Authority with its partnership buildings: 1,640 units checked against HUD's public
    # housing and tax credit files, 569 from the authority's own documents. Lincoln Square is vacant, so 0.
    # Any count from about 1,275 to 3,200 gives the same letter.
    "08af857e-9c96-47ec-9307-0f875d088f39": {
        "units": 2209, "checked": date(2026, 12, 25), "public_housing": True,
        "source": "Housing Authority and federal housing records"},
}

# Landlords with no units on file get no grade, and stay out of the averages and spread that others
# are graded against (David, December 24, 2026). Once utils.get_units_by_group finds a count for them,
# from any source, they are graded like everyone else. A number here instead of None grades them as if they had that many units.
UNITS_WHEN_NONE_PERMITTED = None

# The worst grade that a landlord's only case in the past year (evictions and code violations
# together) can get. GRADE_D holds the landlord at a C overall (David, December 25, 2026, replacing the
# B- of the day before, which was GRADE_C). GRADE_A ignores the case, for an A overall. None counts it
# in full, which can reach a C-. The averages count every case either way.
SINGLE_CASE_WORST_GRADE = GRADE_D

# Count code cases and rental units for whoever owned the property at the time, from the
# ownership table. False, or an empty table, counts them all for the owner on the site.
GRADE_BY_OWNER_AT_THE_TIME = True
# The ownership history starts here, so lists of older code cases go back no further.
OWNERSHIP_RECORDS_START = date(2017, 1, 1)
# An owner's units are those of every property they owned in the past year, the same period
# their cases are counted over. True counts a property owned for part of the year as that
# share of its units. False counts all of its units.
UNITS_BY_SHARE_OF_YEAR = False
# The date the site's own owner list (property and landlord tables) best agrees with. Used when
# none of a property's owner names match the landlord the site lists. Only for a database that
# populate_owners.py has never refreshed: after that, the date of the city list it loaded is used.
SITE_OWNERS_AS_OF = date(2025, 3, 1)
