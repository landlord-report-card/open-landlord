# Automatic eviction loads, alerts and reminders

Evictions now reach the site without a download or a terminal session.

| What | Where | When |
| --- | --- | --- |
| Court PDFs are logged, and new landlords are added to `Matches` as "Needs review" | Apps Script `getBlobs` | Every 8 hours |
| Evictions are loaded from the tenant-free export sheet, with the loader's checks | GitHub Action "Load Evictions" | Daily, 6 AM Albany time |
| The watchdog emails if data goes stale or court emails stop | Apps Script `checkDataFreshness` | Daily, 9 AM |
| The calendar request reminder and weekly digest are emailed | Apps Script `weeklyEmail` | Fridays, 8 AM |
| A confirmation is emailed once both of the week's calendars have been read | Apps Script `getBlobs` | Once a week, within 8 hours of the calendars arriving |
| If they haven't been, a reminder is emailed | Apps Script `remindIfCalendarsMissing` | Daily, 8 AM, Saturday to Thursday |
| "Last updated" dates appear in the site footer | `/api/status` | Always |

Tenant names stay in the Logger sheet. The GitHub job can open only the export sheet, which holds four columns: Caseid, Petitioner, Date and MatchedName. The job refuses any other columns.

## One-time setup

### 1. The public export spreadsheet (5 minutes)

1. In Google Drive, create a spreadsheet named `ALRC public export`. Rename its first tab to `Export`.
2. In cell A1, enter the formula below, using the Logger's address. Click **Allow access** when asked.
   `=IMPORTRANGE("https://docs.google.com/spreadsheets/d/<LOGGER ID>", "Export Log!A:D")`
3. Check that row 1 reads exactly `Caseid`, `Petitioner`, `Date`, `MatchedName`. If it doesn't, fix the headers in `Export Log`, not here.
4. Never widen the range or add columns. The load refuses the file if you do.

### 2. A read-only Google login for GitHub (10 minutes)

1. Go to <https://console.cloud.google.com>, then create a project, for example `alrc-loader`.
2. Open **APIs & Services**, then **Enable APIs**, and enable **Google Sheets API**.
3. Open **IAM & Admin**, then **Service accounts**, and create `evictions-reader`. Grant it **no** roles.
4. Open the account's **Keys** tab, choose **Add key**, then **JSON**. A file downloads.
5. Share `ALRC public export` with the service account's email address (it ends in `iam.gserviceaccount.com`) as a **Viewer**. Leave "Notify" unticked.

### 3. GitHub secrets (2 minutes; needs a repository admin)

In the repository, open **Settings**, then **Secrets and variables**, then **Actions**, and add:

- `GOOGLE_SHEETS_SA_KEY`: the whole contents of the JSON file. Then delete the file from your computer.
- `EVICTIONS_SHEET_ID`: the long ID in the export sheet's address, between `/d/` and `/edit`.

`LANDLORD_DATABASE_URI` already exists, because Pull Data uses it too.

### 4. First run

1. Take a backup with `pg_dump`, as described in the handoff.
2. Open **Actions**, then **Load Evictions**, then **Run workflow**, and leave **Dry run** ticked. Read the summary on the run page.
3. When it looks right, run it again with **Dry run** unticked. After that, the daily schedule loads for real.

### 5. The Apps Script (10 minutes, in the trigger account)

1. Replace the project's `Code.gs` with `apps-script/Code.gs` from this repository.
2. Open **Project Settings** and set the time zone to `America/New_York`.
3. Under **Script properties**, add `REMINDER_EMAILS`. `ALERT_EMAILS` and `CALENDAR_REQUEST_EMAIL` should already be there.
4. Choose `installTriggers` and click **Run** once. Approve the permissions it asks for.

To test it, run `weeklyEmail` and `checkDataFreshness` by hand once.

### Importing approved matches

In the Logger sheet, choose **Evictions Logger**, then **Import matches…**, and pick the CSV. The box lists every change before anything is saved. **Update** then writes `Confirmed owner` and `Status` in `Matches` for the match keys in the file, and touches nothing else.

- The file needs the columns `Match key`, `Landlord name`, `Confirmed owner` and `Status`. Other columns are ignored.
- Importing the same file twice does no harm. Names that aren't in `Matches` are listed and skipped.
- Right after installing a script version that adds this menu, open it once in the trigger account and approve the new permission, so the scheduled jobs keep running.

### Confirmation and reminder emails

These go to `REMINDER_EMAILS`. A week runs from Friday to Thursday, and it's done when both calendars (the Civil part and the Courtroom Calendar part) have been read, even if they held no new cases.

- One calendar alone, the same calendar twice, or a PDF that can't be read doesn't finish the week, so the reminders continue.
- The script can't tell which part a calendar came from. It counts two different calendars as both parts.
- Reminders start only after a Friday `weeklyEmail`. Running it by hand on another day doesn't start them.
- To skip a week, for example when the court is closed, run `stopRemindersThisWeek`.

## When something fails

- **Load Evictions fails:** GitHub emails whoever last edited the workflow's schedule line. The run page shows which check failed. Nothing was changed.
- **A bad load got through:** undo it in `psql`. Name the columns, because their order can differ between the two tables. Add `group_id` to both lists if `eviction_previous` has it.
  `BEGIN; DELETE FROM eviction; INSERT INTO eviction (id, caseid, case_date, petitioner, matched_name) SELECT id, caseid, case_date, petitioner, matched_name FROM eviction_previous; COMMIT;`
  `eviction_previous` holds the table as it was before the latest load.
- **A stale-data email arrives:** it says which dataset is stale and which job to check.

## Rotating secrets

- **Database password:** update `LANDLORD_DATABASE_URI` in GitHub, where Pull Data and Load Evictions share it, and in Heroku's config.
- **Google key:** add a new JSON key to the service account, paste it into `GOOGLE_SHEETS_SA_KEY`, then delete the old key in the Cloud console.

## Tests

    python -m pytest tests
    node apps-script/test-offline.js apps-script/Code.gs
