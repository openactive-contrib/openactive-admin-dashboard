---
title: Publisher reply form
---

# Publisher reply form

How a publisher answers a notification email, and where their answer appears on the
[publisher notification list]({% link publisher-notification-list.md %}).

The draft email on a row with open problems ends with a link to a Jira service desk form. The
link carries the row's id (for example `pn_dummy-leisure`), so whatever the publisher submits
can be matched back to the row it answers. When they submit it, Jira raises a ticket and a Jira
Automation rule posts the answers to the monitoring API, which writes them onto that row.

Keep the link when you edit the draft. A reply sent without it cannot be matched to anything —
see [Replies that match no row](#replies-that-match-no-row) below.

Nothing about a reply is editable here. The reply columns are written only by that automation,
and saving a row sends none of them back, so a steward's edit can never overwrite what a
publisher said and a reply can never disturb a steward's work on the row.

## What the form asks

| On the form | On the row | How it shows |
|---|---|---|
| Organisation (the ticket's summary) | `response_organisation` | **Organisation** in the pop-up, and the check described [below](#a-reply-from-another-organisation) |
| The acknowledgement checkbox | `acknowledged` | **Acknowledged: Yes** or **No** |
| Response status | `response_status` | The **Reply** column and the pop-up's first fact |
| Expected fix date | `fix_by` | **Fixed on** when they say it is fixed, **Fix by** while they are still working |
| What they have done, or plan to do | `response_details` | The paragraph under the facts |
| Any further question | `response_answers` | A Question/Answer table under the details |

**Response status** is the one that colours the row. It offers four options:

| Answer | Reply column | Colour |
|---|---|---|
| Fixed | Fixed | green |
| Fixing | Fixing | amber |
| Need help | Need help | red |
| Not an issue | Not an issue | grey |

Need help is red because it is a queue to act on. Not an issue is grey because it is the
publisher's judgement about the feed, not a measurement of it — check it before you accept it.

A publisher who answered without picking one of the four reads **Replied**, in grey. That is
not an error: the form can be reworded without a release, and an answer the API does not
recognise is kept under **Response status** in the Question/Answer table rather than thrown
away.

## Where a reply shows

- The **Reply** column, between Last contacted and Created. An em dash means nobody has
  answered.
- The **Reply** filter above the table: any reply, no reply, each of the four states, and
  replies from another organisation.
- Three cards in the second row of counters:
  - **Responded** — every publisher who has ever answered, whatever state their row is in
    now, closed rows included. It measures how well the emails land.
  - **Awaiting response** — Open and In progress rows we have contacted and not heard back
    from. A row never contacted is not awaiting anything, so it is not counted here.
  - **Need help** — Open and In progress rows whose reply asked for help.
- The pop-up, when you select the row: the facts, what they wrote, any further answers, and
  **Open the ticket**, which opens the Jira issue in a new tab.

A reply never changes a row's status. A publisher saying they have fixed something is a
claim to check, not a resolution, and the daily job still resolves a row only when the
problems themselves clear. What a reply can do is flag the row for a steward:

| The row is flagged | When |
|---|---|
| **Needs help** | they asked for help, or answered with a status we could not read |
| **Fix overdue** | they said they were fixing it by a date that has now gone by |
| **No reply** | nobody has answered more than 10 days after we made contact |

A promised fix date that has not arrived does the opposite: it holds the **Follow up** chase
back, because we are waiting on them by agreement. Only a promise counts — a publisher who
asked for help and happened to give a date has promised nothing, so that row is still chased.

When a reply says fixed and carries the date, the daily job writes `Publisher said fixed on
<date>` into the row's notes, once. That is the only part of a reply that reaches the
notes, because everything else about it is read-only on both sides.

## A reply from another organisation

The form asks the publisher to name their organisation. When that name is nothing like the one
we hold for the publisher, the Reply cell turns red and reads the state followed by
**· other organisation** — "Fixed · other organisation". The pop-up names both: "The reply
came from Example Software Ltd, not Dummy Pools".

It usually means the email reached someone at a different organisation — a booking platform or
software supplier answering on the publisher's behalf — and the publisher themselves may never
have seen it. That is worth knowing whatever the reply says, which is why the cell is red even
when the answer is "Fixed".

A name that is the other plus a legal suffix is the same organisation: "Dummy Leisure" and
"Dummy Leisure Trust" are not flagged. Only a real difference is.

## Replies that match no row

A reply only reaches the list if it carries the reference from the link in our email. Two
things stop it:

- the form was opened directly rather than through the link, so it carries no reference at
  all; or
- it names a row that has since been deleted.

Either way the API refuses it and stores nothing — there is no record of it anywhere in the
dashboard, and no page can list it. The ticket stays in the Jira queue for someone to pick up
by hand. The panel under the table links to that queue; check it if a publisher says they have
answered and their row still shows no reply.

## Changing the form

The Jira field ids, the four **Response status** labels and any further questions are
configuration on the monitoring API (its `Jira` section), not code, so the form can be edited
without a release. The parser bends rather than breaks: a renamed option, or a date question
turned into a dropdown, costs an empty column and keeps the answer as text in the
Question/Answer table. The only replies refused outright are a body that is not JSON and one
carrying no reference.

The exception worth re-checking after a form edit is **Acknowledged**. It reads a checkbox or
a toggle; a question changed to free text reads as not ticked, because "yep" is not a boolean
and guessing would be worse.

Further questions are an allowlist, not a sweep: an answer appears in the Question/Answer
table only if its field is listed in the API's `Jira:Questions`. That is deliberate — it keeps
a question somebody adds without thinking, an email address or a phone number, from reaching
BigQuery by accident.

The dashboard links out to the queue through `STEWARDS_JIRA_QUEUE_URL`, and the email's form
link is built from `STEWARDS_RESPONSE_FORM_URL`, which must contain `{reference}`.
