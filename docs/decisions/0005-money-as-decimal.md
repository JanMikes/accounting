# 0005 — Money as Decimal, stored as strings

- Status: accepted
- Date: 2026-11-30

## Context
The prototype stored floats (`250000.0`). Floats cannot represent most decimal fractions exactly.

## Decision
`decimal.Decimal` in all layers; commercial rounding (half-up) to cents per line and total;
JSON stores amounts as strings (`"1500.00"`), quantities as strings (`"1"`, `"2.5"`). Each
invoice stores `total` redundantly and the loader verifies it against the items.

## Consequences
Exact arithmetic and a cheap integrity check against inconsistent hand edits.
