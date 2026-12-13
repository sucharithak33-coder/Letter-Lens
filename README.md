# LetterLens

Reads hospital letters arriving at a GP practice. Machine learning models trained on an annotated
dataset find what matters in each letter and highlight it on the PDF, a trained classifier sends the
letter to the right inboxes, and SNOMED CT codes are suggested from the official list. Staff then mark the letter up, comment, code it and file it to the
patient. Every action is recorded in the letter's history.

Python, Django, spaCy, scikit-learn and an SQL database (SQLite by default; PostgreSQL via `DATABASE_URL`). Two apps:
**patients** and **documents**.

**Data:** the letters and patients come from the Kaggle dataset **Synthetic UK GP Hospital Letters**
(https://www.kaggle.com/datasets/mahmadmaqbool/synthetic-uk-gp-hospital-letters). It is fully fictional: patients use NHS England's 999 test NHS numbers, and there are
200 letters in nine types, each with an answer key.

---

## What is in this folder

| Folder / file | What it is |
|---|---|
| `config/` | Django settings and web addresses |
| `patients/` | The patients app (patient list, NHS number checks, staff accounts) |
| `documents/` | The letters app: reading, matching, highlighting, routing, SNOMED CT codes, history |
| `documents/services/reader.py` | Loads the three trained models and reads a letter with them |
| `documents/services/pipeline.py` | What happens to every new letter (text → models → patient match → inboxes) |
| `notebooks/` | The three notebooks: 01 data and cleaning, 02 training, 03 evaluation |
| `trained_models/` | The three trained models, saved by notebook 02 (so the app works straight away) |
| `data/clean/` | The cleaned data made by notebook 01 |
| `data/results/` | The evaluation results made by notebook 03 |
| `templates/`, `static/` | The web pages, CSS and JavaScript |
| `requirements.txt` | The Python packages to install |

Not included (each person makes or downloads their own): the database, the Kaggle dataset, the SNOMED CT
files and the `.env` file with your Gmail password.

---

## Set it up from scratch

Every command below is typed in a terminal **inside the project folder** (the one with `manage.py` in it). In VS Code:
**File → Open Folder…** → that folder, then **Terminal → New Terminal**.

### 1. What you need installed

| Tool | Why | Where to get it |
|---|---|---|
| Python **3.10, 3.11 or 3.12** (not 3.13; spaCy 3.7 does not support it yet) | Runs LetterLens | https://www.python.org/downloads/ (on Windows, tick **Add python.exe to PATH** when installing) |
| VS Code (optional) with the **Python** and **Jupyter** extensions | Opens the code and the notebooks | https://code.visualstudio.com |
| A Kaggle account (free) | Download the letters dataset | https://www.kaggle.com |
| An NHS TRUD account (free) | The official SNOMED CT codes | https://isd.digital.nhs.uk/trud |
| A test Gmail account (free, optional) | The inbox the hospital letters arrive in | https://accounts.google.com/signup |
| Tesseract (optional) | Reads scanned letters that have no text layer | Mac: `brew install tesseract`; Windows: https://github.com/UB-Mannheim/tesseract/wiki |

### 2. Get the code

Either download it from https://github.com/sucharithak33-coder/Letter-Lens (**Code → Download ZIP**,
then unzip it), or:
```bash
git clone https://github.com/sucharithak33-coder/Letter-Lens.git
cd Letter-Lens
```

### 3. Install LetterLens

**Mac / Linux**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**Windows (PowerShell or Command Prompt)**
```bat
py -3.10 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

When it works, the terminal line starts with `(.venv)`. Do the `activate` line again every time you open a
new terminal. From here on the commands are the same on Mac and Windows.

### 4. Create the `.env` file

Make a new file called exactly `.env` (with the dot, no other ending) in the project folder, next
to `manage.py`, and paste this into it:

```ini
DEBUG=True

# --- Gmail inbox (optional) ------------------------------------------------------------
# Leave these lines starting with "# " until you have done "Connecting the Gmail inbox" below.
# Until then letters are collected from the data/inbox folder.
# INBOX_SOURCE=imap
# IMAP_HOST=imap.gmail.com
# IMAP_PORT=993
# IMAP_USER=your-test-address@gmail.com
# IMAP_PASSWORD=your16characterapppassword
# IMAP_MAILBOX=INBOX
```

Everything else has a working default. Other settings you can add if you need them:
`SECRET_KEY` (any long random text, for a real deployment), `DATABASE_URL` (e.g.
`postgres://user:pass@localhost:5432/letterlens` to use PostgreSQL instead of SQLite) and
`ALLOWED_HOSTS`.

The `.env` file holds your password, so it is never uploaded to GitHub (it is listed in `.gitignore`).

### 5. Create the database and the accounts

```bash
python manage.py migrate           # creates the database (letterlens.sqlite3)
python manage.py seed_staff        # six test accounts, password: letterlens-demo
python manage.py createsuperuser   # optional: your own login (email can be left blank)
```

The test accounts are `reception`, `gp`, `safeguarding`, `pharmacist`, `nurse` and `manager`, all
with the password `letterlens-demo`. Only `manager` can open the admin pages.

### 6. Install SNOMED CT

1. Sign in to TRUD and subscribe to **SNOMED CT UK Monolith Edition, RF2: Snapshot**:
   https://isd.digital.nhs.uk/trud/users/guest/filters/0/categories/26/items/1799/releases.
   Approval usually arrives by email within a day.
2. Download the latest release from the item's **Releases** tab, a zip file named like
   `uk_sct2mo_43.0.0_….zip`, into `data/snomed/`. Leave it zipped.
3. Import it (about a minute; use your own file name):
   ```bash
   python manage.py import_snomed --rf2 data/snomed/uk_sct2mo_43.0.0_20260923000001Z.zip
   ```
   This keeps about 243,000 active clinical concepts with all their synonyms (about 650,000
   searchable wordings).
4. Once the import has finished, the zip is no longer needed and can be deleted. The codes are now
   in the database. The TRUD licence means each person downloads their own copy, so the SNOMED CT
   files are not in this repository.

Smaller option: TRUD also publishes the primary care cluster list (`GPData_Cluster_Refset_….csv`,
about 62,000 concepts, no synonyms). Put that file in `data/snomed/` and run
`python manage.py import_snomed` with no arguments. It works, but it misses common conditions such
as osteoarthritis.

### 7. Load the dataset from Kaggle

1. Open **Synthetic UK GP Hospital Letters** on Kaggle:
   https://www.kaggle.com/datasets/mahmadmaqbool/synthetic-uk-gp-hospital-letters
2. Sign in and press **Download**. You get a zip file (usually `archive.zip` in Downloads).
3. Load it; this unzips it into `data/dataset/` and adds the 150 patients and the 200 letters:
   ```bash
   python manage.py import_dataset ~/Downloads/archive.zip          # Mac
   python manage.py import_dataset %USERPROFILE%\Downloads\archive.zip   # Windows Command Prompt
   ```
   (Use your own path if the zip is somewhere else. If it is already unzipped into `data/dataset/`,
   just run `python manage.py import_dataset`.)

### 8. The notebooks: explore the data, train and evaluate the models

The trained models are already in `trained_models/`, so this step is only needed to see how they were
made or to train them again. The notebooks need step 7 (the dataset) first.

Open them in VS Code (choose the `.venv` Python as the kernel) or with `jupyter notebook`, and run each
one from top to bottom (**Run All**, or **Kernel → Restart & Run All**), in this order:

| Notebook | What it does | Saves |
|---|---|---|
| `01_eda_and_cleaning.ipynb` | Explores the dataset (counts, missing values, NHS numbers, duplicates, text length, labels, inboxes) and cleans it | `data/clean/` |
| `02_training.ipynb` | Turns the answer keys into labelled spans, splits the letters 70/15/15, trains the NER model, the certainty classifier and two routing models, and keeps the better routing model | `trained_models/` |
| `03_evaluation.ipynb` | Measures the models once on the test letters (RQ1, RQ2), analyses the routing mistakes, and makes the SNOMED CT sheet to check by hand (RQ3) | `data/results/` |

Training takes about three minutes on a laptop. Running notebook 02 again replaces the models in
`trained_models/`. The app always reads letters with the models saved there.

### 9. Read the letters and open the app

```bash
python manage.py process_documents   # the models read every letter (about two minutes for 200)
python manage.py runserver           # then open http://127.0.0.1:8000
```
Sign in as `reception` (password `letterlens-demo`), or with your own account. The routed inboxes are
off until you switch them on in **Settings**. Press **Ctrl+C** in the terminal to stop the app.

### 10. Check everything works

```bash
python manage.py test              # 33 automated tests, should end with "OK"
```

### If something goes wrong

| Problem | Fix |
|---|---|
| `python` / `py` is not recognised | Python is not installed or not on PATH. Reinstall and tick **Add python.exe to PATH** (Windows), or use `python3` (Mac). |
| `No module named django` (or spacy) | The `.venv` is not active. Run the `activate` line from step 3 again. |
| spaCy fails to install | Your Python is too new. Install Python 3.10 and make the `.venv` again with it. |
| Windows says running scripts is disabled | In PowerShell run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or use Command Prompt instead. |
| `That port is already in use` | The app is already running in another terminal. Use that one, or `python manage.py runserver 8001`. |
| Letters say "unread" / no findings | Run `python manage.py process_documents` (step 9). |
| Scanned letters go to **Exceptions** | Expected without Tesseract. Install it (step 1) and press **Read again**. |

---

## Using it

**Folders (left):**
- **My inbox:** letters you are filing.
- **Practice inbox:** shared, unclaimed post.
- **Routed inboxes:** Safeguarding, Mental health, Referrals, Results, Bloods and Pharmacy.
- **Exceptions** and **Completed**.

Like Docman, anyone can read a letter. Pressing **Start filing** (only once the patient is matched)
moves it into your inbox and switches on the toolbar. **Complete** files it to the patient; there is no
putting it back. A letter sent to a routed inbox is finished there, with that inbox's own **Done** or
**Not required**.

**The letter (middle):**
- Toolbar: **Select** (select text, then choose), **Highlight** (drag over an area), **Note**,
  **Code box** and **Redact**.
- Everything saves immediately. Hover over a mark to see who made it and when, and to remove it.
- **Matched automatically ▾** shows every check behind the patient match.
- **⋯** holds Read again, the downloads, Change patient and Reject.

**Right panel:**
- **Details:** the summary and the model's findings (click one to jump to it), codes, comments and inboxes.
- **History:** every action. A "Show downloads" box appears when a letter has been downloaded.

**Settings:** which inboxes are used, which kinds of finding are kept, highlight colours (by default
yellow for information, green for actions and blue for medicines), the workflow, **Model confidence**
(how sure the routing model must be before a letter goes to each inbox), and the SNOMED CT status.

Letters sent to the mental health inbox are shown at the top of every list, so they are seen the same day.

---

## Connecting the Gmail inbox

Letters arrive by email, as they do in a practice. Until the inbox is connected, letters are collected
from the `data/inbox` folder instead (drop a `.pdf`, `.docx`, `.txt` or `.eml` file in it and press
**Check for new letters**).

**Use a separate test Gmail account.** Every email in it is treated as a hospital letter. Never use
your personal email, and send only the synthetic letters; never real patient letters.

1. **Make the test account.** Go to https://accounts.google.com/signup and create a new Gmail address
   just for LetterLens.
2. **Turn on 2-Step Verification.** Signed in to the test account, open https://myaccount.google.com,
   go to **Security** (or **Security & sign-in**) → **2-Step Verification** → **Turn on**, and follow
   the steps (a phone number is needed). Google only allows app passwords once this is on.
3. **Make an app password.** Open https://myaccount.google.com/apppasswords, type the name
   `LetterLens` and press **Create**. Google shows a 16-character password in four groups
   (e.g. `abcd efgh ijkl mnop`). Copy it now; Google will not show it again.
4. **Check IMAP is on.** In Gmail open **Settings (gear) → See all settings → Forwarding and
   POP/IMAP**. If there is an **IMAP access** option, choose **Enable IMAP** and **Save Changes**
   (new Gmail accounts have it on already).
5. **Fill in `.env`.** Open the `.env` file from step 4 of the setup. Remove the `# ` from the start of
   the six lines and put in your test address and the app password **without the spaces**:
   ```ini
   INBOX_SOURCE=imap
   IMAP_HOST=imap.gmail.com
   IMAP_PORT=993
   IMAP_USER=your-test-address@gmail.com
   IMAP_PASSWORD=abcdefghijklmnop
   IMAP_MAILBOX=INBOX
   ```
   Save the file. Never put the password anywhere else, and never upload `.env`.
6. **Restart the app.** In the terminal press **Ctrl+C**, then `python manage.py runserver` again.
7. **Send a test letter.** From any email address, send an email to the test address with a letter
   attached as a PDF or Word file (for example one of the PDFs in the Kaggle dataset's `letters`
   folder). An email with no attachment is read from its text instead.
8. **Collect it.** In LetterLens press **Check for new letters** (top left), or run
   `python manage.py poll_inbox`. The letter appears in the **Practice inbox**, already read by the
   models.

LetterLens opens the mailbox **read-only**: it never sends, moves, deletes or marks email as read. It
remembers each email's Message-ID, so the same email is never brought in twice.

**If it does not connect:** an "authentication failed" message means the address or app password is
wrong (type the password with no spaces, or make a new app password). "IMAP_HOST is not set" means the
`# ` is still at the start of the lines in `.env`, or the app was not restarted.

To go back to the folder, put the `# ` back in front of the six lines and restart the app.

---

## Measuring how well the models do

Run `notebooks/03_evaluation.ipynb`. The models are measured once on the **test letters**, which were kept
back during training, and the results go to `data/results/`:
- `evaluation.json`: precision, recall and F1 for each kind of finding, certainty accuracy, and routing for
  each inbox for **both** routing models (RQ1, RQ2);
- `evaluation-mistakes.csv`: every finding the NER model missed or added on the test letters;
- `routing-errors.csv`: every wrong routing decision on all the letters;
- `snomed-check.csv`: the top official code for each diagnosis in the test letters. Mark the last column
  `yes` or `no` by hand, then run section 6 of the notebook again to get the RQ3 score.

## Rules the code keeps

- **Only the trained models decide what is important.** There are no keyword rules. Without trained
  models the letter is marked unread; nothing is guessed.
- **Every finding is the letter's own words.** The NER model marks spans of the text, so it cannot
  invent a detail. A highlight is drawn only where those words appear exactly once.
- **Codes come only from the official list.** The best matches in SNOMED CT are suggested; nothing
  types a code, and a person chooses.
- **Matching is a gate.** One valid NHS number, one patient, a date of birth that agrees, the surname
  present, and no OCR. Otherwise a person matches it.
- **Routing only adds.** A letter never leaves the practice inbox until a person completes it.
- **The history is append-only.**

## Known limitations

- The dataset's letters are synthetic and follow a small number of layouts, so the models score very
  highly on them. Real letters are far more varied, and the models would need training on real,
  annotated letters before they could be trusted.
- The routing model can mistake "already referred" (somebody else did it) for a request to refer.
- Not for real patients: real use would need clinical safety work (DCB0129/DCB0160), a link to the GP
  clinical system (e.g. EMIS) and letters through NHS MESH.
