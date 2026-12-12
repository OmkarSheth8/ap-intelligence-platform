# Privacy and data handling

**Upload only synthetic or non-confidential documents.** This is a public demonstration.

| Data | Where it goes | How long |
|---|---|---|
| Files you upload | Your session's private folder on the server (named by document id) | Until you press **Reset demo**, or 120 minutes after your last activity, when the folder is deleted |
| Your session's ledger (corrections, approvals, postings, payments, audit log) | A private SQLite file in the same folder | Same as above |
| Assistant conversation | Your browser session's memory on the server | Until reset or the session ends |
| Text of an uploaded document (live AI on) | Sent to OpenAI's Responses API for extraction; PDFs as the file, Word and Excel as the text the app read | Sent with `store=false`; OpenAI's API data-retention terms apply (abuse-monitoring logs may be kept for a limited period) |
| Assistant question and the selected records (live AI on) | Sent to OpenAI's Responses API | As above |
| The question's text for retrieval (live AI on) | Sent to OpenAI's embeddings API | As above |
| Usage counts and spending totals | A small server-side ledger of amounts and request counts, without document content | Reset with the server's temporary storage |

- The sample invoices replay recorded extractions: they are **not** sent anywhere.
- With no API key configured, or after a limit is reached, nothing is sent to any AI service.
- Payment details are masked in assistant records (only the last four digits of an account appear anywhere).
- No analytics or tracking are added by the application (Streamlit usage statistics are disabled).
- No account, name or e-mail is asked for; personas are simulated.

The application never posts to a real ERP, contacts a bank, or sends e-mail.
