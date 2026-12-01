SELECT invoice_id, amount_cents
FROM invoices
WHERE status = 'paid' AND issued_on < :through_date
ORDER BY invoice_id;
