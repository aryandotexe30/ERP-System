// Rupee amounts in words, with lakh and crore, as printed on Indian invoices.
const ONES = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"];
const TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"];

function spell(n) {
  if (n < 20) return ONES[n];
  if (n < 100) return `${TENS[Math.floor(n / 10)]}${n % 10 ? `-${ONES[n % 10]}` : ""}`;
  for (const [size, name] of [[1e7, "crore"], [1e5, "lakh"], [1e3, "thousand"], [100, "hundred"]]) {
    if (n >= size) return `${spell(Math.floor(n / size))} ${name}${n % size ? ` ${spell(n % size)}` : ""}`;
  }
  return "";
}

export function amountInWords(value) {
  const paise = Math.round(Math.abs(Number(value || 0)) * 100);
  const rupees = Math.floor(paise / 100);
  const text = `${rupees ? spell(rupees) : "zero"} rupees${paise % 100 ? ` and ${spell(paise % 100)} paise` : ""} only`;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** GST state codes: the first two digits of a GSTIN. */
export const STATES = [["01", "Jammu and Kashmir"], ["02", "Himachal Pradesh"], ["03", "Punjab"], ["04", "Chandigarh"], ["05", "Uttarakhand"], ["06", "Haryana"], ["07", "Delhi"], ["08", "Rajasthan"], ["09", "Uttar Pradesh"], ["10", "Bihar"],
  ["11", "Sikkim"], ["12", "Arunachal Pradesh"], ["13", "Nagaland"], ["14", "Manipur"], ["15", "Mizoram"], ["16", "Tripura"], ["17", "Meghalaya"], ["18", "Assam"], ["19", "West Bengal"], ["20", "Jharkhand"], ["21", "Odisha"], ["22", "Chhattisgarh"],
  ["23", "Madhya Pradesh"], ["24", "Gujarat"], ["26", "Dadra and Nagar Haveli and Daman and Diu"], ["27", "Maharashtra"], ["29", "Karnataka"], ["30", "Goa"], ["31", "Lakshadweep"], ["32", "Kerala"], ["33", "Tamil Nadu"], ["34", "Puducherry"],
  ["35", "Andaman and Nicobar Islands"], ["36", "Telangana"], ["37", "Andhra Pradesh"], ["38", "Ladakh"], ["97", "Other territory"]];
export const stateName = (code) => Object.fromEntries(STATES)[code] || code;

export const GSTIN = { pattern: "[0-9]{2}[A-Za-z]{5}[0-9]{4}[A-Za-z][1-9A-Za-z][Zz][0-9A-Za-z]", patternHelp: "15 characters, such as 27AAACS5678G1Z9" };
export const GST_RATES = [["0", "0%"], ["0.25", "0.25%"], ["3", "3%"], ["5", "5%"], ["12", "12%"], ["18", "18%"], ["28", "28%"], ["40", "40%"]];
