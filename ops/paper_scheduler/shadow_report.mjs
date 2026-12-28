/** Local-only report from an explicitly exported shadow timing JSON file. */
import fs from "node:fs";
import calendar from "./calendar.mjs";
import { summarizeShadow } from "./shadow_clock.mjs";

const [day, asOfUtc, file, extra] = process.argv.slice(2);
if (!day || !asOfUtc || !file || extra || !asOfUtc.endsWith("Z")) {
  console.error("Usage: node shadow_report.mjs YYYY-MM-DD AS_OF_UTC_Z exported_rows.json");
  process.exit(1);
}
try {
  const rows = JSON.parse(fs.readFileSync(file, "utf8"));
  console.log(JSON.stringify(summarizeShadow(day, rows, Date.parse(asOfUtc), calendar), null, 2));
} catch (error) {
  // Message is validation-only; never print exported contents or credential data.
  console.error(error.message);
  process.exit(1);
}
