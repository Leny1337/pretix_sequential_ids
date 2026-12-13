# pretix-sequential-ids

[![PyPI](https://img.shields.io/pypi/v/pretix-sequential-ids)](https://pypi.org/project/pretix-sequential-ids/)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://pypi.org/project/pretix-sequential-ids/)
[![pretix](https://img.shields.io/badge/pretix-%E2%89%A5%202025.1-3b1c4a)](https://pretix.eu)
[![License](https://img.shields.io/github/license/Leny1337/pretix_sequential_ids)](https://github.com/Leny1337/pretix_sequential_ids/blob/main/LICENSE)
[![Tests](https://github.com/Leny1337/pretix_sequential_ids/actions/workflows/tests.yml/badge.svg)](https://github.com/Leny1337/pretix_sequential_ids/actions/workflows/tests.yml)
[![Code Style](https://github.com/Leny1337/pretix_sequential_ids/actions/workflows/style.yml/badge.svg)](https://github.com/Leny1337/pretix_sequential_ids/actions/workflows/style.yml)

**Consecutive, human-readable ticket numbers for [pretix](https://pretix.eu)** – start numbers,
car or table numbers, membership numbers, raffle tickets.

| Rule | Numbers |
|---|---|
| prefix `A-`, 3 digits | `A-001`, `A-002`, `A-003`, … |
| prefix `{year}/`, 4 digits | `2026/0001`, `2026/0002`, … (new counter every year) |
| prefix `CAR-` for the main ticket, `U-` for everyone | `CAR-001` + `U-001`, passenger add-on `U-002` |

The number is stored as the answer to a hidden question, so it shows up everywhere pretix shows
answers – order details, exports, the check-in app, the REST API – and can be printed on tickets
and badges and used in emails.

## Features

**Numbering**
- Rules are set up with a form in the event settings, with a live preview of the format.
- Prefix, suffix, minimum number of digits, first number; `{year}`, `{yy}`, `{month}` placeholders.
- Assigned when the order is **paid**, when it is **placed**, or at the **first entry scan**.
- All products or selected products; optional separate counter for every date of a series.
- Numbers existing tickets with one click (background task); add-ons and positions added later
  are numbered, too.
- Safe under load: tickets paid at the same moment never get the same number.

**Check-in and raffles**
- *Group presence* page: every main ticket with its add-ons (e.g. a car with driver and
  passengers) and who of them has not been scanned yet.
- Export *Sequential numbers (e.g. for a raffle)*: one line per number, filtered to people who
  have been scanned in or are currently present.

**Everywhere else**
- PDF tickets and badges, email placeholders `{sequential_number}` / `{sequential_numbers}`.
- REST API for the rules, warning about duplicate numbers, rules copied with cloned events and
  products, every number and rule change in the log.
- Data shredder that removes the numbers from the order log.
- English, German (formal and informal) and Polish.

## Quick start

```sh
pip install pretix-sequential-ids
python -m pretix migrate
python -m pretix rebuild
```

1. Enable the plugin in *Event → Settings → Plugins*.
2. Go to *Event → Settings → Sequential numbers* → **Add a numbering rule**.
3. Choose a name, the format and when the number is assigned. Keep *Create a new hidden question
   automatically* or pick an existing question of type *Text* (or *Number*, without prefix,
   suffix or padding).
4. Save. If you already have orders, click **Number existing tickets now**.

The development version can be installed with
`pip install git+https://github.com/Leny1337/pretix_sequential_ids.git`.

## How numbers are calculated

- The next number is the highest existing answer in *exactly* the rule's format
  (`prefix + digits + suffix`) plus one, or the first number if there is none yet. Numbers
  corrected by hand are taken into account, and several rules can share a question with
  different prefixes.
- A ticket that already has a number is never renumbered; numbers of canceled tickets are not
  reused.
- Assignments are serialised with a row lock (PostgreSQL), so parallel payments never produce
  the same number.
- Errors in the plugin are logged and never block a payment, an order or a check-in.

Hidden questions are not shown to customers – use the email placeholders or print the number on
the ticket.

## Example: numbers at the gate and a raffle

Every car and every person gets a number only when they arrive, and everyone present takes part
in a raffle.

1. Products: *Car ticket* (driver) with the add-on *Extra passenger*.
2. Rule **Car**: prefix `CAR-`, 3 digits, *at the first successful entry scan*, product
   *Car ticket*, new question.
3. Rule **Attendee**: prefix `U-`, 3 digits, *at the first successful entry scan*, products
   *Car ticket* and *Extra passenger*, new question. Every rule needs its own question.
4. At the gate, scan the car ticket **and** every passenger ticket. Numbers follow the scan
   order (offline scanners: the upload order).
5. *Check-in → Group presence* (filter *Incomplete*) shows groups where somebody is still
   missing – a passenger who has not arrived, or a passenger who came before the driver.
6. Raffle: *Orders → Export → Sequential numbers*, rule *Attendee*, status *Scanned in at least
   once* or *Currently present*.

## Numbers on tickets and badges

The PDF layout editor (tickets, and badges with the *Badges* plugin) offers two kinds of text
fields:

| Text field | Shows | Car ticket / passenger add-on |
|---|---|---|
| *Sequential number* | all numbers of the ticket | `CAR-001, U-001` / `U-002` |
| *Question: &lt;question&gt;* | the number of one rule; add-ons fall back to their main ticket | *Question: Car*: `CAR-001` / `CAR-001` |

So a passenger's badge can show their own number and the number of their car.

**Printing at the gate:** with check-in rules, add a text field to the badge layout and enable
badge printing in pretixSCAN. The check-in response already contains the number assigned by that
scan. This only works while the scanner is **online** – offline, the number is assigned when the
scan is uploaded. To remind staff to scan all passengers, set a *check-in text* on the main
product.

## Duplicate numbers

The plugin never assigns a number twice. If two tickets end up with the same number because an
answer was edited by hand, the rule list shows a warning with links to the affected orders.

## REST API

`/api/v1/organizers/{organizer}/events/{event}/sequence_rules/` – same permission as the event
settings.

| Request | |
|---|---|
| `GET`, `POST` `sequence_rules/` | list / create rules |
| `GET`, `PATCH`, `PUT`, `DELETE` `sequence_rules/{id}/` | read / change / delete a rule |
| `POST sequence_rules/backfill/` | number existing tickets for all active rules → `{"assigned": 3}` |
| `POST sequence_rules/{id}/backfill/` | the same for one rule |
| `GET sequence_rules/{id}/duplicates/` | numbers that more than one ticket has |

Fields: `name`, `active`, `trigger` (`order_paid`, `order_placed`, `checkin`), `question` (ID),
`all_products`, `limit_products` (IDs), `prefix`, `suffix`, `zero_pad`, `start_from`,
`per_subevent`, read-only `next_number`. The numbers themselves are question answers in pretix'
order API.

## Development

Requires Python 3.11+, GNU gettext and, optionally, [uv](https://docs.astral.sh/uv/).

```sh
make dev         # .venv with the plugin and dev dependencies (uv, or venv + pip >= 25.1)
make test        # compiles translations and runs the tests
make lint        # black, isort, flake8 – same checks as in CI
make format
make localegen   # update translation files after changing strings
make build       # build the package
```

Inside an existing pretix virtualenv, use `pip install -e . --group dev` instead of `make dev`.

Tests against PostgreSQL (including parallel assignments):

```sh
docker run --rm -d --name pretix-pg -p 5432:5432 \
  -e POSTGRES_USER=pretix -e POSTGRES_PASSWORD=pretix -e POSTGRES_DB=pretix postgres:16
PRETIX_CONFIG_FILE=tests/ci_postgres.cfg make test
docker stop pretix-pg
```

**Releasing:** bump `__version__` in `pretix_sequential_ids/__init__.py` and publish a GitHub
release tagged `v<version>` – the release workflow uploads it to PyPI.

## Security

Please report vulnerabilities privately, see [SECURITY.md](https://github.com/Leny1337/pretix_sequential_ids/blob/main/SECURITY.md).

## License

[Apache License 2.0](https://github.com/Leny1337/pretix_sequential_ids/blob/main/LICENSE)
