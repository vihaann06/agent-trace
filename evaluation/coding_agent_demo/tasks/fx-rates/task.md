# Currency conversion

Create `fx/rates.py` defining `RATES`: a dict from currency code to the number of units of that
currency per 1 US dollar, with exactly the values in `data/rates.csv`. Then implement `convert` in
`fx/__init__.py` using `RATES`: convert through US dollars and round the result to 2 decimals. Make
the tests pass.
