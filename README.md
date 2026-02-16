# HNB Exchange Rates CLI

CLI tool for fetching Croatian National Bank exchange rates from [https://api.hnb.hr/](https://api.hnb.hr/).

## Features

- Input params:
  - `date from`
  - `date to`
  - `currency`
  - `export format` (`csv`, `excel`, `terminal`)
  - optional `base amount` for daily conversion to EUR + total EUR sum
- Fetches rates for the given date range and filters by currency.
- Outputs to terminal or exports to CSV/Excel.

## Setup

No third-party dependencies are required. Use Python 3.10+.

## Usage

```bash
python hnb_cli.py --date-from 2024-01-01 --date-to 2024-01-10 --currency USD --format terminal
```

### Export to CSV

```bash
python hnb_cli.py --date-from 2024-01-01 --date-to 2024-01-10 --currency USD --format csv
```

### Export to Excel

```bash
python hnb_cli.py --date-from 2024-01-01 --date-to 2024-01-10 --currency USD --format excel
```

### Custom output path

```bash
python hnb_cli.py --date-from 2024-01-01 --date-to 2024-01-10 --currency USD --format csv --output /tmp/usd_rates.csv
```

### Daily EUR conversion and total

```bash
python hnb_cli.py --date-from 2024-01-01 --date-to 2024-01-10 --currency USD --format terminal --base-amount 50
```

You can also use `--base-eur` as an alias for `--base-amount`.

## Notes

- The API endpoint used is `https://api.hnb.hr/tecajn-eur/v3`.
- Dates must be provided in `YYYY-MM-DD` format.
- Currency code is case-insensitive (`usd` and `USD` both work).
- EUR conversion formula is: `converted_eur = base_amount / middle_rate`.
  This assumes `base_amount` is in the selected currency and `middle_rate` is quoted as currency per 1 EUR.
