const SHORT_WORDS = {
  avenue: "ave", bl: "blvd", boulevard: "blvd", court: "ct", drive: "dr", ex: "ext", lane: "ln", place: "pl", road: "rd",
  so: "s", street: "st", terrace: "ter", north: "n", south: "s", east: "e", west: "w",
};

function words(street) {
  return (street.toLowerCase().replace(/'/g, "").match(/[a-z]+|\d[\da-z]*/g) || []).map(word => SHORT_WORDS[word] || word);
}

// Whether every word of part is also in whole, counting repeats.
function includesWords(whole, part) {
  const left = words(whole);
  return words(part).every(word => {
    const at = left.indexOf(word);
    if (at >= 0) left.splice(at, 1);
    return at >= 0;
  });
}

// "123 N LAKE AVE" becomes "123 N Lake Ave". Text that already has small letters stays as it is.
function readable(street) {
  if (/[a-z]/.test(street)) return street;
  return street.replace(/\b([A-Z])([A-Z]+)/g, (_, first, rest) => first + rest.toLowerCase());
}

/*
 * A property's street address, once, without the city.
 * The city's list gives most addresses twice: "123 N LAKE AVE - 123 N Lake Ave, Albany, NY, 12206".
 * If one half says more, such as a unit number or N or S, this returns that half.
 * If they disagree, this returns both, because we can't tell which is right.
 */
export function streetAddress(address) {
  const [first, ...rest] = (address || "").replace(/, Albany\b.*$/i, "").replace(/\s+/g, " ").trim().split(" - ");
  if (!rest.length) return readable(first);
  const second = rest.join(" - ");
  if (includesWords(second, first) || words(first).join("") === words(second).join("")) return readable(second);
  if (includesWords(first, second)) return readable(first);
  return readable(first) + " - " + readable(second);
}

// The same, with the city, state and ZIP code.
export function fullAddress(address) {
  const city = (address || "").match(/, Albany\b.*$/i);
  return streetAddress(address) + (city ? city[0] : "");
}

// An owner's mailing address. The city leaves "PO Box" off some, as in "6632, Albany, NY 12206". A number
// alone reads like half a street address, so this shows only the city. Blank when there is nothing to show.
export function mailingAddress(address) {
  const [street, ...rest] = (address || "").split(", ");
  if (/[a-z]/i.test(street)) return address;
  return /[a-z]/i.test(rest.join("")) ? rest.join(", ") : "";
}
