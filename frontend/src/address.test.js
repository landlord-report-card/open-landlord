import { fullAddress, mailingAddress, streetAddress } from './address';

test.each([
  ["123 N LAKE AVE - 123 N Lake Ave, Albany, NY, 12206", "123 N Lake Ave"],
  ["85 SHERMAN ST, Albany, NY, 12210", "85 Sherman St"],
  ["1110 WESTERN AVE - 1110 Western Ave, Albany, NY", "1110 Western Ave"],
  ["53 KRUMKILL CT WEST - 53 Krumkill Court West, Albany, NY, 12208", "53 Krumkill Court West"],
  ["35 ODELL ST - 35 O'dell St, Albany, NY, 12202", "35 O'dell St"],
  ["", ""],
])("shows %s once", (address, shown) => {
  expect(streetAddress(address)).toBe(shown);
});

test.each([
  ["399 STATE ST - 399 State St - Unit 605, Albany, NY, 12210", "399 State St - Unit 605"],
  ["25A PINE LN - 25A Pine Lane (Unit 4), Albany, NY, 12203", "25A Pine Lane (Unit 4)"],
  ["270 HUDSON AVE UNIT 202 - 270 Hudson Ave, Albany, NY, 12210", "270 Hudson Ave Unit 202"],
  ["148 N ALLEN ST - 148 Allen St, Albany, NY, 12206", "148 N Allen St"],
  ["5A TREMONT ST - TREMONT ST, Albany, NY, 12205", "5A Tremont St"],
])("keeps the fuller half of %s", (address, shown) => {
  expect(streetAddress(address)).toBe(shown);
});

test.each([
  ["127 ARCH ST - 154 Grand St, Albany, NY, 12202", "127 Arch St - 154 Grand St"],
  ["13 PUTNAM ST - 15 Putnam St, Albany, NY, 12202", "13 Putnam St - 15 Putnam St"],
  ["644A MADISON AVE - 644 Madison Ave, Albany, NY, 12208", "644A Madison Ave - 644 Madison Ave"],
])("shows both halves of %s", (address, shown) => {
  expect(streetAddress(address)).toBe(shown);
});

test("the full address keeps the city and ZIP code", () => {
  expect(fullAddress("399 STATE ST - 399 State St - Unit 605, Albany, NY, 12210")).toBe("399 State St - Unit 605, Albany, NY, 12210");
  expect(fullAddress("123 N LAKE AVE")).toBe("123 N Lake Ave");
});

test.each([
  ["200 S Pearl St, Albany, NY 12202", "200 S Pearl St, Albany, NY 12202"],
  ["6632, Albany, NY 12206", "PO Box 6632, Albany, NY 12206"],
  ["11-600, Albany, NY 12211", "PO Box 11-600, Albany, NY 12211"],
  [". ., . .....", ""],
  [null, ""],
])("shows the mailing address %s", (address, shown) => {
  expect(mailingAddress(address)).toBe(shown);
});
