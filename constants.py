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

# Landlords with no permitted units are graded as if they had this many units. How to grade
# them is still to be decided, so this keeps the site's behavior in one place.
UNITS_WHEN_NONE_PERMITTED = 1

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
