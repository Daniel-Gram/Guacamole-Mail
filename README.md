# Guacamole-Mail
## Spam filter

New mail in the Inbox goes through these checks in order. The first one that decides wins:

1. The sender is on the **allowed** list, or is one of your contacts → Inbox
2. The sender (or their `@domain`) is on the **blocked** list → Spam
3. Your mail server already flagged it (`X-Spam-Flag` / `X-Spam-Status`) → Spam
4. The **offline AI model** is at least *n*% sure it is spam → Spam. You choose *n* under File → Spam filter…; the default is 80%.

Manage the lists under **File → Spam filter…**, or right-click a mail and choose **Mark as spam…** / **Not spam…**.
Moving mail to Spam only happens in the app. The copy on the server stays in the Inbox.

The AI model is [`tony4194/distilbert-spamEmail`](https://huggingface.co/tony4194/distilbert-spamEmail) (Apache-2.0),
a DistilBERT model trained on English Enron emails. The app runs it with ONNX Runtime, so it needs neither PyTorch nor the internet.
Because it only learned English, mail in other languages (e.g. Danish) is only checked by steps 1–3.

## Build

The model file is not in git (67 MB). Create it once before running or building the app:

```sh
uv run --group export python scripts/export_spam_model.py   # writes assets/spam_model/
```

This downloads the CPU-only PyTorch build (export step only). Without the model file the app still works,
but only with the lists and the server's spam flags.

Bundle the model folder when building with PyInstaller:

```sh
uv run --with pyinstaller pyinstaller main.py --name "Guacamole Mail" --windowed \
    --add-data "assets/spam_model:assets/spam_model" \
    --exclude-module torch --exclude-module transformers --exclude-module onnx --exclude-module sympy
```

On Windows, use `;` instead of `:` in `--add-data`. The `--exclude-module` flags matter: if the export packages are still
installed, PyInstaller otherwise bundles PyTorch, and the build grows from about 190 MB to 1.5 GB.
(Running `uv sync` first also removes them.)
