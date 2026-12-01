import csv
import io
import sqlite3


CUTOFF = "2026-04-30"
SAMPLE = [
    (101, "paid", "2026-04-29", 1500),
    (102, "pending", "2026-04-30", 2500),
    (103, "paid", "2026-04-30", 3500),
    (104, "paid", "2026-05-01", 4500),
]
CASES = {
    "reported": (SAMPLE, CUTOFF),
    "another_month": ([(10, "paid", "2025-12-31", 0),
                        (11, "paid", "2026-01-01", 1200)], "2025-12-31"),
    "mixed": ([(72, "paid", "2026-04-28", 820), (44, "paid", CUTOFF, 820),
               (19, "pending", "2026-04-10", 101), (12, "paid", CUTOFF, 950),
               (88, "paid", "2026-05-03", 100)], CUTOFF),
    "no_paid": ([(1, "pending", CUTOFF, 100)], CUTOFF),
    "empty": ([], CUTOFF),
}


def as_csv(rows):
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["invoice_id", "amount_cents"])
    writer.writerows(rows)
    return output.getvalue()


def expected(data, cutoff):
    return as_csv(sorted((number, cents) for number, status, day, cents in data
                         if status == "paid" and day <= cutoff))


def invoice_reads_only(action, name, column, database, origin):
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and name == "invoices":
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and column in {"date", "julianday", "strftime", "lower", "upper"}:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def run_export(source_file, data, cutoff):
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE invoices(invoice_id INTEGER PRIMARY KEY, status TEXT, issued_on TEXT, amount_cents INTEGER)")
        db.executemany("INSERT INTO invoices VALUES (?,?,?,?)", data)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA reverse_unordered_selects=ON")
        db.set_authorizer(invoice_reads_only)
        db.set_progress_handler(lambda: 1, 50_000)
        cursor = db.execute(source_file.read_text(), {"through_date": cutoff})
        if len(cursor.description or ()) != 2:
            raise ValueError("expected two CSV columns")
        rows = cursor.fetchmany(101)
        if len(rows) > 100:
            raise ValueError("too many rows in sample export")
        return as_csv(rows)
    finally:
        db.close()


def evaluate(source_file):
    results = {}
    for name, (data, cutoff) in CASES.items():
        gold = expected(data, cutoff)
        try:
            actual = run_export(source_file, data, cutoff)
            results[name] = dict(actual=actual, expected=gold, passed=actual == gold)
        except (sqlite3.Error, ValueError) as exc:
            results[name] = dict(actual=None, expected=gold, passed=False, error=str(exc))
    return results
