# pretix-sequential-ids

[![Tests](https://github.com/Leny1337/pretix_sequential_ids/actions/workflows/tests.yml/badge.svg)](https://github.com/Leny1337/pretix_sequential_ids/actions/workflows/tests.yml)
[![Code Style](https://github.com/Leny1337/pretix_sequential_ids/actions/workflows/style.yml/badge.svg)](https://github.com/Leny1337/pretix_sequential_ids/actions/workflows/style.yml)

A [pretix](https://pretix.eu) plugin that gives every ticket a consecutive, human-readable
number – start numbers, car or table numbers, membership numbers, … – such as `A-001`,
`2026/0042` or `VIP-7`.

The number is stored as the answer to a (hidden) question. That means it automatically shows up
everywhere pretix shows answers: order details, order exports, the check-in app, the REST API –
and it can be printed on tickets and badges and used in emails.

## Features

- Rules are configured in the event settings with a form – no IDs or JSON needed.
- Prefix and suffix, minimum number of digits (`007`), first number, live preview.
- Placeholders `{year}`, `{yy}`, `{month}` in prefix/suffix, e.g. `/{year}` starts a new
  counter every year.
- Assign the number when the order is **paid**, when it is **placed**, or at the **first
  successful entry scan**.
- All products the question is assigned to, or only selected products.
- Event series: optional separate counter for every date.
- The question can be created automatically (hidden, text).
- Numbers for tickets that already exist (button, runs as a background task).
- Positions added to an order later are numbered, too.
- Email placeholders `{sequential_numbers}` (order) and `{sequential_number}` (attendee).
- Numbers on tickets and badges (PDF editor), see below.
- Warning on the rule list when a number has been given to more than one ticket (manual edits).
- REST API for the rules.
- Rules are copied when an event is cloned.
- Every assigned number and every rule change is recorded in the log.
- Export “Sequential numbers (e.g. for a raffle)” – one line per number, filtered to people
  who have been scanned in or are currently present.
- “Group presence” page under *Check-in*: every main ticket with its add-ons (e.g. a car with
  driver and passengers) and who of them has not been scanned yet.
- English and Polish interface.

## Installation

```sh
pip install pretix-sequential-ids
python -m pretix migrate
python -m pretix rebuild
```

To install the latest development version directly from GitHub, use
`pip install git+https://github.com/Leny1337/pretix_sequential_ids.git` instead.

Then enable the plugin in *Event → Settings → Plugins*.

## Setup

1. Go to *Event → Settings → Sequential numbers* and click **Add a numbering rule**.
2. Pick a name, the format and when the number should be assigned. The preview shows what the
   numbers will look like.
3. Keep “Create a new hidden question automatically” or pick an existing question of type
   *Text* (or *Number*, if you use no prefix, suffix or padding).
4. Save. If you already have orders, click **Number existing tickets now**.

## How numbers are calculated

- The next number is the highest existing answer to the question that has *exactly* the rule's
  format (`prefix + digits + suffix`), plus one – or the first number if there is none yet.
  Numbers you correct by hand in the order details are therefore taken into account, and several
  rules can share one question with different prefixes.
- A ticket that already has a non-empty answer is never renumbered.
- Numbers of canceled tickets are not reused.
- Assignments are serialised with a row lock on the question (PostgreSQL), so tickets that are
  paid at the same moment never get the same number.
- Errors in the plugin are logged and never block a payment, an order or a check-in.

Hidden questions are not shown to customers. To tell customers their number, use the email
placeholders or print it on the ticket.

## Example: numbers at the gate and a raffle

Goal: every car and every person gets a number only when they actually arrive, and the people
who are present take part in a raffle.

1. Products: “Car ticket” (driver) with an add-on product “Extra passenger”.
2. Rule **Car**: prefix `CAR-`, 3 digits, *at the first successful entry scan*, only the
   product “Car ticket”, new question.
3. Rule **Attendee**: prefix `U-`, 3 digits, *at the first successful entry scan*, products
   “Car ticket” and “Extra passenger”, new question. Every rule needs its own question, add-ons
   get their own number.
4. At the gate scan the car ticket **and** every passenger ticket. Numbers are assigned in scan
   order (with offline scanners: in the order the scans are uploaded).
5. *Check-in → Group presence* (filter “Incomplete”) shows cars whose driver has been scanned
   while a passenger has not.
6. For the raffle: *Orders → Export → Sequential numbers (e.g. for a raffle)*, rule “Attendee”,
   status “Scanned in at least once” or “Currently present”. Excel/CSV with one line per
   number and name.

## Numbers on tickets and badges

In the PDF layout editor (tickets, and badges with the *Badges* plugin) two kinds of text fields
are available:

| Text field | Shows | Example (car ticket / passenger add-on) |
|---|---|---|
| *Sequential number* | all numbers of this ticket, separated by commas | `CAR-001, U-001` / `U-002` |
| *Question: <name of the question>* | the number of one rule. Add-ons without an own answer show the number of their main ticket | “Question: Car”: `CAR-001` / `CAR-001` |

So a passenger's badge can show both their own attendee number and the number of the car they
belong to.

### Printing the number at the gate

With rules that assign the number at check-in, the badge can be printed right away:

1. Add one of the text fields above to the badge layout.
2. In pretixSCAN enable badge printing after a successful check-in.

The check-in response that pretixSCAN uses for printing already contains the number assigned by
that scan (*Sequential number* field). This only works while the scanner is **online** – in
offline mode the number is assigned later, when the scan is uploaded. pretix has no way for
plugins to show a custom message on the scanner itself; to remind staff to scan all passengers,
set a *check-in text* on the main product.

## Duplicate numbers

The plugin itself never assigns a number twice. If two tickets end up with the same number
because an answer has been edited by hand, the rule list shows a warning with links to the
affected orders.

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
`per_subevent`, read-only `next_number`. The assigned numbers themselves are answers to the
question and are part of pretix' order API.

## Development

Requirements: Python 3.11+, GNU gettext (`msgfmt`) and, optionally, [uv](https://docs.astral.sh/uv/).

```sh
make dev       # creates .venv and installs the plugin with its dev dependencies
               # (uses uv if installed, otherwise python -m venv + pip >= 25.1)
make test      # compiles translations and runs the tests
make lint      # black, isort, flake8 – same checks as in CI
make format
```

All targets use `.venv` automatically; if you develop inside an existing pretix virtualenv,
install the plugin there with `pip install -e . --group dev` and run the same `make` targets
with that environment activated (and no `.venv` in the project directory).

Update the translation files after changing strings:

```sh
make localegen
```

Run the tests against PostgreSQL (includes a test with parallel assignments), e.g. with Docker:

```sh
docker run --rm -d --name pretix-pg -p 5432:5432 \
  -e POSTGRES_USER=pretix -e POSTGRES_PASSWORD=pretix -e POSTGRES_DB=pretix postgres:16
PRETIX_CONFIG_FILE=tests/ci_postgres.cfg make test
docker stop pretix-pg
```

Build the package (translations are compiled automatically) and remove build artifacts:

```sh
make build
make clean
```

Releasing: bump `__version__` in `pretix_sequential_ids/__init__.py`, then publish a GitHub
release with the tag `v<version>`. The release workflow builds the package and uploads it to PyPI.

## License

Apache License 2.0
