from datetime import date

DEFAULT_PAGE_SIZE = 50
DEFAULT_PAGE_NUMBER = 1
DEFAULT_SORT_BY = "property_count"
DEFAULT_SORT_DIRECTION = "desc"

SEARCH_DEFAULT_MAX_RESULTS = 100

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

# Several issued permits at one building address can be renewals of each other, or permits
# for different units (101 S Pearl St has one permit per floor or wing). True adds up permits
# that name different units. False counts only the latest permit for each address.
ADD_PERMITS_FOR_OTHER_UNITS = True
# Two addresses on one parcel with the same count and building size, at least this large,
# are one building filed twice.
SAME_BUILDING_MIN_UNITS = 20

# Unit counts a person read from the city's permit site because the rules can't read them, by parcel
# (David approved these December 25, 2026). Each holds until the city issues a permit after "checked".
UNIT_CORRECTIONS = {
    # Permit RCODE24-268684 lists 223 units by address. It ran out December 3, 2026, and the renewal,
    # RCODE26-291079, is open with violations. The permits still on file are old ones with no unit list.
    "64.27-2-45": {"units": 223, "checked": date(2026, 12, 25)},  # 107 Lincoln Ave, DV Apartments
    "64.28-1-18": {"units": 9, "checked": date(2026, 12, 25)},  # 718 Central Ave, RCODE25-271788
    "65.37-2-8": {"units": 4, "checked": date(2026, 12, 25)},  # 523 Central Ave, RCODE25-275035
    # Four permits under slightly different addresses add up to 86, but the building has 81 units.
    "65.16-3-16.1": {"units": 81, "checked": date(2026, 12, 25)},  # 425 N Pearl St
}

# Landlords with no permitted units on file get no grade, and stay out of the averages and spread
# that others are graded against (David, December 24, 2026). Some do have rental units, such as the
# Housing Authority. Once utils.get_units_by_group finds a count for them, from any source, they are
# graded like everyone else. A number here instead of None grades them as if they had that many units.
UNITS_WHEN_NONE_PERMITTED = None

# The worst grade that a landlord's only case in the past year (evictions and code violations
# together) can get. GRADE_C holds the landlord at a B- overall (David, December 24, 2026). GRADE_A
# ignores the case, for an A overall. None counts it in full. The averages count every case either way.
SINGLE_CASE_WORST_GRADE = GRADE_C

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
# none of a property's owner names match the landlord the site lists. Update it when the owner
# data is refreshed.
SITE_OWNERS_AS_OF = date(2025, 3, 1)
