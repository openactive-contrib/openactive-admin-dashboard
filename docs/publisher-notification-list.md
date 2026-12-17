---
title: Publisher notification list
---

# Publisher notification list

One row per publisher with open problems, kept by the stewards team. Unlike every other page,
these rows are **stored**: the daily batch does not rewrite them, and your edits are saved.

Rows are created and kept up to date by the
[publisher notification job]({% link publisher-notification-job.md %}), which runs at 08:07
each day. It adds new problems, refreshes the figures on the ones already listed, and marks a
problem resolved once its incident has closed. When every problem on a row is resolved, the
job sets the row's status to **Resolved** (green in the table), keeps the problems on it with
the date each one resolved in the **Resolved** column, and adds the note "All problems
resolved as of <date>; review and close." Check the problems really are fixed, then close the
row. If a problem comes back first, the row goes back to **In progress** if it has a date
contacted, or **Open** if not. While something on a row is still open, a resolved problem is
removed from an **Open** row; on an **In progress** row it stays until you have told the
publisher (see below). Apart from those status changes, the job never changes the status,
responsible person, contact or date contacted, and it leaves the notes on a new row empty for
you.

The cards above the table count rows by status: open, in progress, resolved and closed, plus
the open or in progress rows never contacted. A red dot beside the page in the sidebar
means at least one row is still **Open**.

The **Publisher** name links to the publisher's dataset site and opens it in a new tab.
**Created** is when the row was added, in UK time. The last column, **Problems (JSON)**, is
the row's problems exactly as stored; click a cell to expand it.

## What needs attention

A row is flagged, and sorts to the top, when its status is **Open** or **In progress** and:

- it has never been contacted, or
- the last contact was more than 5 days ago, or
- nobody has replied more than 10 days after we made contact. This replaces the follow-up
  reason rather than joining it: past 10 days of silence the row reads **No reply**, not
  **Follow up**, or
- the publisher asked for help, or answered with a response status we could not read. The
  second case matters because a reply we cannot classify counts as answered, so without it
  such a publisher would sit in no queue at all, or
- the publisher said they were fixing it by a date that has now gone by, or
- one of its problems has passed its Slack alert threshold: a dataset-wide stall at 5 days,
  a single-feed stall on a Slot or ScheduledSession feed at 10 days, or a feed ingestion
  error at 10 days, or
- one of its problems has been resolved since the publisher was last contacted. This applies
  to **In progress** rows. The reason reads "<monitor> resolved on <date>: let the
  publisher know", and the problem's **Resolved** column shows the date.

A **Resolved** row is waiting to be closed, not contacted, so it is never flagged as never
contacted or due a follow-up. It is flagged only to tell the publisher: when it has a date
contacted earlier than a problem's resolved date.

A row is **not** flagged for a follow-up while the publisher has promised a fix by a date
that has not arrived: we are waiting on them by agreement, and chasing before the date is
noise. Only a promise holds the chase back. A publisher who asked for help and happened to
give a date has promised nothing, so that row is still chased.

A flagged row's **Needs attention** cell is red. It names each kind of reason once: **Never
contacted**, **Follow up**, **No reply**, **Needs help**, **Fix overdue**, **Past threshold**
or **Tell publisher**. Select the row to see the full reasons. Closed and Excluded rows never alert and are hidden unless you turn on
**Show closed and excluded**, or pick that status in the **Status** filter.

## Working a row

1. Select the row. A pop-up opens with its problems, the reasons it is flagged and a draft
   email. Close it with the **×** or by clicking outside it.
2. Edit the draft if you need to and copy it into your mail client. The dashboard does not
   send email, and edits to the draft are not saved. If the row has a decline in future
   sessions, first check the decline isn't seasonal (for example winter activities); the
   dashboard shows a reminder.

   If the row still has open problems, the draft ends with a link to the publisher reply
   form. The link fills in the row's id (for example `pn_dummy-leisure`), so the reply can
   be matched back to this row. Keep the link when you edit the draft. To use a different
   form, set `STEWARDS_RESPONSE_FORM_URL`; it must contain `{reference}`, where the id goes.
   What the form asks, and where the answers appear, is the
   [publisher reply form]({% link publisher-response-form.md %}).
3. Under **Update this row**, set the status, the person responsible, the contact and the
   date contacted, add a note, and press **Save** at the bottom right of the pop-up. The
   pop-up stays open and says the row was saved.
4. When the publisher has fixed everything, set the status to **Closed**. A row whose
   problems have all cleared by themselves is set to **Resolved** for you, not closed: check
   its problems, then close it.
5. When the problems will **not** be fixed and you don't want them raised again, set the
   status to **Excluded** instead of Closed. For example, the platform says the publisher is
   being offboarded, but the dataset stays in the catalogue and keeps showing as stalled.

Saving changes only those five fields; the problems on the row are kept exactly as they were.

## Excluded rows

Closing a row does not stop the daily job: if a problem is still open the next morning, it is
raised again on a new row. An **Excluded** row does stop it. While a row is Excluded, the job
raises nothing for:

- the row's dataset, and every dataset its problems name, from any monitor. This covers a
  later feed error on the same dataset as well as the stall you excluded;
- any incident stored on the row, even one with no dataset.

Problems on the publisher's other datasets are still raised. The job never changes an
Excluded row, and each run's summary lists what it held back as "excluded on <row>". Write
why in the notes. To lift the exclusion, set the row to any other status; the job then raises
anything still open on the next run.

## Deleting

**Delete row** (red, beside **Save**) removes the row and its problems and notes permanently,
after you confirm inside the pop-up. Prefer **Closed** for a row that is finished: it keeps
the history. Don't delete an **Excluded** row, because the exclusion goes with it.
