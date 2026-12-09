# Guacamole-Mail
## Spam filter

Every new incoming mail is sorted into Inbox or Spam by our own filter. That includes mail from Gmail's own spam
folder: the mail server's verdict is ignored. The checks run in order, and the first one that decides wins:

1. The sender is on the **allowed** list, or is one of your contacts → Inbox
2. You have written to the sender before, or the mail replies to a mail you sent → Inbox
3. The sender (or their `@domain`) is on the **blocked** list → Spam
4. The mail contains enough typical spam phrases (the **word filter**) → Spam
5. Otherwise → Inbox

The word filter (`mailFunctions/spam_words.py`) holds hand-written English and Danish phrases. Each phrase
gives 1–4 points, plus a few signs in how the mail is written (subject in capitals, "!!!", big money amounts,
shortened links). A mail goes to Spam at 5 points by default, so one ordinary word like "free" or "tilbud" is
never enough on its own. The English phrases are inspired by Apache SpamAssassin's phrase rules. There is no
public Danish list, so the Danish part covers scams common in Denmark (parcel fees, MitID, SKAT, banks, prizes).

Under **File → Spam filter…** you can manage the blocked and allowed lists, turn the word filter on or off, set
how many points make a mail spam, and use **Re-check mail** to sort Inbox and Spam again. Re-check never moves
mail you moved yourself. You can also right-click a mail and choose **Mark as spam…** / **Not spam…**.
Sorting only happens in the app: the copy on the server stays where it is.

## Build

```sh
uv run --with pyinstaller pyinstaller main.py --name "Guacamole Mail" --windowed
```
