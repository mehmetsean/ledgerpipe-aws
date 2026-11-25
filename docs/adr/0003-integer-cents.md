# ADR 3: Integer cents everywhere

Status: accepted.

Context: floating point money drifts, and the source data from synthbiz is integer cents.

Decision: money columns stay integer cents in every layer. The gold views built so far keep integer cents and have no display columns.

Consequence: any dollar display is planned to divide at read time.
