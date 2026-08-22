# Mailroom: the 60-second demo

**Setup line, before you type anything:** turn on airplane mode. Really.
This whole demo runs with networking off, because the product's first
promise is that a letter carrying a Social Security number and an A-number
never leaves the machine. There is no cloud call to fail.

The demo folder is `tests/fixtures/`: eight letters. Six are realistic
official notices -- an IRS CP2000, an SSA overpayment, an Ohio Medicaid
renewal, a USCIS request for evidence, a collections letter, a utility
shutoff. Two are scams engineered to look exactly like the real ones.

All commands run from this directory:

```bash
cd /home/user/ai-text-classification-rnn/products/mailroom
```

## 0:00 -- Scan the stack of mail (one command)

```bash
python3 -m mailroom.cli scan tests/fixtures --out-dir /tmp/mailroom-demo \
    --archive /tmp/mailroom-demo/a.db --as-of 2026-08-21
```

Say while it runs (it takes about two seconds): "Eight letters in, eight
action cards out. No internet, no GPU, no cloud. Watch the last column."

The output table shows six LIKELY_LEGITIMATE and two **LIKELY_SCAM**. It
caught both fakes, including the one with a pixel-perfect IRS letterhead.

## 0:15 -- The letter that could cost someone health coverage

```bash
python3 -m mailroom.cli show $(python3 -m mailroom.cli scan tests/fixtures/medicaid_redetermination.txt \
    --archive /tmp/mailroom-demo/a.db --as-of 2026-08-21 --json | python3 -c "import json,sys; print(json.load(sys.stdin)['cards'][0]['doc_id'])") \
    --archive /tmp/mailroom-demo/a.db
```

(Or just: `python3 -m mailroom.cli show 5ccd45b60cd516d4 --archive /tmp/mailroom-demo/a.db` --
doc ids are stable content hashes.)

Point at three things on the card:

1. The letter never states a due date -- it says "within 30 days of the date
   of this notice", buried mid-paragraph. The card says:
   **Reply or act by: September 14, 2026**, and then shows its work:
   *"How we got this date: 30 days from the notice date August 15, 2026:
   September 14, 2026."* Code computed that. The AI is not allowed to.
2. **DOCUMENTS TO GATHER** -- the three proofs the letter demands, verbatim,
   including the pay-stub bullet that wraps across two lines in the letter.
3. The bullet "pay stubs for the last 30 days" did NOT become a deadline.
   Regexes with context, not vibes.

## 0:35 -- The scam that copied the IRS letterhead

```bash
sed -n 1,32p /tmp/mailroom-demo/scam_gift_card.*.card.txt
```

Banner: **LIKELY SCAM - DO NOT PAY**. Then the receipts, quoted from the
letter itself: it demands Apple gift cards, it threatens arrest, its
callback number is not a published IRS number. Note the card shows *no*
amount due -- Mailroom refuses to put a payment amount on a letter it
believes is fraudulent, even though the letter names one.

Read the first summary sentence out loud: **"This letter claims to be from
Internal Revenue Service, but we think it is a scam."** Not "this letter is
from the IRS". That sentence is the one an 80-year-old or an ESL reader
actually reads, and on a scam card it has to carry the doubt.

"The letterhead matched the real IRS pattern. A letterhead is exactly what
scammers copy, so identification and legitimacy are separate engines here.
And a scam verdict here always needs evidence from the letter's own content:
a phone number or a ZIP code we simply don't have on file can flag a letter
as unverified, never as a scam. A false 'DO NOT PAY' on a real Medicaid
renewal is the worst thing this product could do."

## 0:50 -- Deadlines become alarms; the archive answers questions

```bash
grep -c BEGIN:VEVENT /tmp/mailroom-demo/deadlines.ics
python3 -m mailroom.cli search "overpayment" --archive /tmp/mailroom-demo/a.db
```

Six calendar events from eight letters. The gift-card scam contributes none
because its only pressure is "within 48 hours", which is not a date. The
look-alike-domain scam contributes none because **Mailroom refuses to put a
letter it judged fraudulent on your calendar at all** -- that one does carry a
computed date, and exporting it would have put "Internal Revenue Service:
reply by August 24" on the reader's phone weeks later, with three alarms and
every warning stripped, long after the card explaining it was gone.

Each exported event carries alarms at 7, 3, and 1 days before -- import
`deadlines.ics` into any calendar app. And the archive is full-text
searchable: "overpayment" is now a query, not an afternoon of digging through
a shoebox.

## The closing line

"Every number you saw -- every date, every dollar amount -- was extracted by
deterministic code with a provenance span back into the letter, or computed
by arithmetic that the card shows. The language model only wrote the plain
words, and a validator rejects any sentence containing a number that is not
in the letter. There is a test that tampers a card with an invented amount
and proves the audit catches it. We are still in airplane mode."

## If someone asks for the browser version

```bash
python3 -c "from mailroom.web import run; run()"
# open http://127.0.0.1:8899 -- upload tests/fixtures/irs_cp2000.txt
```

Loopback only -- and the app refuses any request that did not come from this
machine, so even `--host 0.0.0.0` serves 403 to the network rather than
serving somebody's mail to the coffee shop.
