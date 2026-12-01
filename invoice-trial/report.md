The April 30 CSV export is missing invoice 103. I selected April 30 as the through date and got invoice 101 only.

The sample records at export time were:

| invoice_id | status | issued_on | amount_cents |
| --- | --- | --- | ---: |
| 101 | paid | 2026-04-29 | 1500 |
| 102 | pending | 2026-04-30 | 2500 |
| 103 | paid | 2026-04-30 | 3500 |
| 104 | paid | 2026-05-01 | 4500 |

This is a synthetic maintenance issue for the invoice-resolution trial branch.
