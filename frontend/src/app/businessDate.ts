/** The company's business date: today in IST (Asia/Kolkata), as YYYY-MM-DD, never the browser's
 * zone and never UTC. `new Date().toISOString().slice(0, 10)` is the UTC date, which is still
 * YESTERDAY in India between 00:00 and 05:30 IST; the server judges every business date in IST. */
export const istToday = (d: Date = new Date()) =>
  new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(d);
