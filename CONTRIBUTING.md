# Contributing

This toolkit lets the Omniport noticeboard search the text of PDF notices and open them in a mobile-friendly viewer, so think about a student opening a notice on their phone between classes.
It is part of MergeFest 2026 by IMG, IIT Roorkee.

## Setup

You need Git, Python 3.10 or newer and Node 22.13 or newer (Node 24 is easiest).
Check with `python --version` and `node --version`.
On Linux and macOS the command may be `python3` instead of `python`; on Ubuntu you may also need `sudo apt install python3-venv`.

Fork the repo on GitHub, then clone your fork:

```sh
git clone https://github.com/<your-username>/mergefest-pdf-toolkit.git
cd mergefest-pdf-toolkit
git remote add upstream https://github.com/IMGIITRoorkee/mergefest-pdf-toolkit.git
```

### Backend

In one terminal:

```sh
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python manage.py migrate
python manage.py add_pdfs ../samples/*.pdf
python manage.py runserver
```

On Windows in PowerShell, two lines are different:

```powershell
.venv\Scripts\Activate.ps1
python manage.py add_pdfs (Get-ChildItem ..\samples\*.pdf).FullName
```

If PowerShell says running scripts is disabled, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.
In Command Prompt, activate with `.venv\Scripts\activate.bat`.

`add_pdfs` should list the five sample notices.
One of them (`sports-winter-timings-scan.pdf`) is a scanned notice: without OCR set up it says `"no text found"`; with Tesseract and the optional `ocr` packages installed it uses OCR to extract the text.
Open <http://127.0.0.1:8000/api/pdf/documents/> to check the API is working.

#### Optional: OCR for scanned PDFs

If you want `add_pdfs` and `reindex` to extract text from scanned PDFs, install the optional Python OCR dependencies and the Tesseract binary:

```sh
# in backend/, with the venv active
pip install -e ".[ocr]"
```

Then install Tesseract OCR for your OS:

- **Linux (Ubuntu / Debian):** `sudo apt install tesseract-ocr`
- **Linux (Fedora / RHEL):** `sudo dnf install tesseract`
- **macOS (Homebrew):** `brew install tesseract`
- **Windows:** `winget install --id=UB-Mannheim.TesseractOCR -e` (or run the [UB-Mannheim Tesseract installer](https://github.com/UB-Mannheim/tesseract/wiki)), and make sure `C:\Program Files\Tesseract-OCR` is on your `PATH`.

To also OCR Hindi (and bilingual English + Hindi) scans, install the Hindi language data (`hin.traineddata`):

- **Linux (Ubuntu / Debian):** `sudo apt install tesseract-ocr-hin`
- **Linux (Fedora / RHEL):** `sudo dnf install tesseract-langpack-hin`
- **macOS (Homebrew):** `brew install tesseract-lang`
- **Windows:** In the UB-Mannheim installer, expand **Additional language data (download)** and select **Hindi**; or download `hin.traineddata` from [`tesseract-ocr/tessdata_fast`](https://github.com/tesseract-ocr/tessdata_fast) into `C:\Program Files\Tesseract-OCR\tessdata\` (or a folder pointed to by `TESSDATA_PREFIX`).

Check `tesseract --list-langs` (it should list `eng` and `hin`), then set `PDF_TOOLKIT_OCR_LANGUAGES = "eng+hin"` in your Django settings (the default is `"eng"` so servers with only English installed keep working). If a configured language isn't installed, `add_pdfs` and the admin report the missing language instead of silently falling back to English.

Open a new terminal and check `tesseract --version`. If you already added scanned PDFs before setting up OCR, run `python manage.py reindex` to extract their text. Without Tesseract installed, everything still works normally and scanned pages simply stay blank.

OCR runs on a page with no text, on a page pypdf can't read, and on a page with a little text (under 200 characters, such as a "Digitally signed by" stamp or a page number) that pictures cover at least half of, i.e. a scan. A short notice with a logo keeps its text as it is. When OCR runs on a page that had some text, every line of that text is kept and none is stored twice.

Running `reindex` on a machine without OCR keeps the text OCR found earlier, as long as the file hasn't been replaced.

The PDFs the extraction tests use are made by `backend/tests/pdfs.py`. To try them yourself, `python tests/pdfs.py ../some-folder` writes a PDF with one broken page, a stamped scan, and the pages that show when OCR runs.

#### Table extraction

`.[dev]` also installs the optional `tables` extra, here and in CI, so the table tests always run. After changing `pdf_toolkit/tables.py`, see how many cells come out right:

```sh
# in backend/, with the venv active
pytest tests/test_table_accuracy.py -s
```

The test fails if the numbers drop, if something that isn't a table is read as one, or if a wrong table is marked certain. If they improve, raise the numbers at the top of the file.
Run `python manage.py reindex` to update documents you already added.

#### Duplicate and revised notices

After changing `pdf_toolkit/versions.py`, see how many duplicates and revisions are found in the labelled notices in `tests/versions/`:

```sh
# in backend/, with the venv active
pytest tests/test_version_accuracy.py -s
python ../scripts/score_versions.py       # the same for other thresholds
python ../scripts/benchmark_versions.py   # the time to add a document to 50,000
```

The test fails if a notice that is still valid would be hidden, or if fewer duplicates or revisions are found. If more are found, raise the numbers at the top of the file. The threshold is chosen on the families marked `"tune": true` in `manifest.json`, and the others show whether it holds on notices it wasn't chosen on, so don't tune on those.

`scripts/make_versions.py` writes the notices, and `texts.json` with the text read from each, so the tests use real OCR output without needing Tesseract. Running it again needs Tesseract, a font with Devanagari and Chromium (see the top of the file), and other versions of those can change the scans' text and with it the numbers.

Activate the venv again whenever you open a new terminal in `backend/`.
Your prompt shows `(.venv)` when it's active.
To use the Django admin at <http://127.0.0.1:8000/admin/>, run `python manage.py createsuperuser` first.

### Viewer

The demo app, in another terminal:

```sh
cd viewer
npm ci
npm run dev
```

Then open <http://localhost:5173>.
The demo gets its notices from the backend if it's running.
Without the backend it shows the files in `samples/`, and search is turned off.

To work on the viewer alone, you don't need the backend at all.

To try it on your phone, connect the phone to the same Wi-Fi, run `npm run dev -- --host`, and open the Network address it prints (usually the one starting with 192.168).
Search works there too if the backend is running.

## Checks

Run these before pushing.
CI runs the same ones on your pull request.

```sh
# in backend/, with the venv active
pytest
ruff check .
ruff format .
python manage.py makemigrations --check --dry-run

# in viewer/
npm test
npm run lint
npm run format
npm run build
npm run build:demo

# install Chromium, Firefox and WebKit once, then run Playwright checks
npx playwright install chromium firefox webkit
npm run test:a11y
```

`ruff format .` and `npm run format` fix the formatting of your files, so commit what they change.
CI only checks formatting, so a file you forgot to format fails there.
If you changed `models.py`, run `python manage.py makemigrations` and commit the new migration too.

CI also runs the backend tests on Python 3.10 with Django 4.1, the versions Omniport uses, and builds the viewer for older browsers because Omniport still builds with webpack 4.
If something only works on the newest versions, it won't work in Omniport.

## Picking an issue

Issues are labelled [easy](https://github.com/IMGIITRoorkee/mergefest-pdf-toolkit/labels/easy), [medium](https://github.com/IMGIITRoorkee/mergefest-pdf-toolkit/labels/medium) and [hard](https://github.com/IMGIITRoorkee/mergefest-pdf-toolkit/labels/hard).
If this is your first time here, start with an easy one.

Comment on an open issue to ask for it, and wait to be assigned before starting.
If the issue asks for a proposal, post your plan as a comment first and wait for a maintainer to agree.

Each issue ends with "Done when", what has to work before it's merged, and "Attach", what to put in the pull request to show it.

Follow the MergeFest rules at <https://mergefest.channeli.in>.

Start each issue on a new branch from an up-to-date `main`:

```sh
git checkout main
git pull upstream main
git checkout -b jump-to-page
```

## Pull requests

- One issue per pull request, from a branch in your fork.
- The pull request must close that issue (`Closes #12`), and you must be assigned to it (CI fails without it).
- The title says what the pull request does, e.g. "Add a jump-to-page box to the toolbar".
- It becomes the commit message when merged, so leave out issue numbers and prefixes like `feat:`.
- If it isn't finished yet, open it as a draft.
- Add or update tests when you change behaviour: `backend/tests/` with pytest, `viewer/test/` with Vitest.
- Changes to the viewer or the demo need screenshots, before and after if you changed something that was already there, and a screen recording if it involves scrolling, zooming or anything that moves.
- Changes to the backend need the output of the command or API call you changed.
- Fill in every section of the pull request template: a **Summary** that shows the change as a diff, tree or diagram, **Evidence** as a before and after, and the **Merge Danger** (can a revert undo it, and what could break).

## Review

Every pull request needs two things before it can be merged:

- **CI passes.** The `CI passed` and `Linked issue` checks must be green.
- **A maintainer approves it.** Maintainers are listed in [`.github/CODEOWNERS`](.github/CODEOWNERS) and are asked to review automatically, along with this repo's reviewers, when you open the pull request or mark it ready.

Reviewers may ask for changes. Push new commits to the same branch instead of opening a new pull request, reply to every comment, and resolve a conversation only once you've dealt with it. A new push dismisses earlier approvals, so ask for a re-review when you're done. Maintainers squash-merge, so your pull request title becomes the commit message.

## Ground rules

### Test documents

Only two kinds of PDF can go into this repo:

- made-up ones, like those from `scripts/make_samples.py`
- notices that were already published to all students, on the noticeboard or the institute website

Never add no-dues forms, bhawan documents, grade sheets, or anything with a person's name, enrolment number, phone number or email address, even from your own documents.
If you're not sure about a PDF, ask on the issue before adding it.

## Reporting bugs and security issues

To report a bug, open an issue with the bug report form.

Don't open a public issue for a security problem, such as a way to leak data or run code you shouldn't. Message a maintainer from [`.github/CODEOWNERS`](.github/CODEOWNERS) privately instead.

## AI tools

You can use AI tools, but say which ones in the pull request, and be ready to explain every line of your code.
