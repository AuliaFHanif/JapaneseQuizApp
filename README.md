# Japanese Kanji Quiz App

A comprehensive, minimalist, web-based Japanese Kanji reading and meaning quiz application. Designed to help learners of all levels practice their Kanji skills, ranging from complete beginners (JLPT N5) to advanced learners (JLPT N1).

---

## Key Features

### Complete JLPT Coverage
Practice Kanji vocabulary across all Japanese Language Proficiency Test (JLPT) levels:
- **N5**: Beginner basics.
- **N4**: Elementary kanji and vocabulary.
- **N3**: Intermediate kanji.
- **N2**: Upper-intermediate to advanced.
- **N1**: Advanced proficiency.

### Highly Customizable Quizzes
Tailor each session to your exact study needs:
- **Difficulty Settings**: Choose between *Easy*, *Medium*, or *Hard*. The application intelligently aggregates the vocabulary available for your selected JLPT level and displays the exact number of words available for each difficulty.
- **Quiz Length**: Practice in short bursts or take a full test by choosing 10, 20, 50, or 100 questions per session.
- **Word Categories (Parts of Speech)**: Focus your studies by filtering questions to only include *Verbs*, *Nouns*, or *Adjectives*.
- **Multiple Quiz Modes**:
  - **Reading Mode**: Focus purely on your ability to read the Kanji.
  - **Reading + Meaning Mode**: Test both your reading comprehension and your understanding of the English meaning simultaneously.

### Comprehensive Dictionary & Reference
More than just a quiz app, this includes built-in reference tools:
- **Dictionary Page**: Search and browse the entire vocabulary database.
- **Word Detail & Kanji Detail Pages**: Dive deep into specific words and individual Kanji characters to understand their details, readings (Onyomi/Kunyomi), and meanings.

### Progress Tracking
- **Stats Dashboard**: Keep track of your learning journey. The app monitors your quiz history, calculating accuracy and identifying areas for improvement over time.

### Minimalist UI/UX
- **Sepia Theme**: A beautifully designed, eye-friendly sepia and warm-toned interface that reduces eye strain during long study sessions.
- **Responsive Design**: Built to work flawlessly across devices, adapting seamlessly to desktop and mobile screens.
- **Smooth Animations**: Subtle micro-interactions and transitions (like soft fade-ins) create a premium, modern feel.

---

## Project Structure

```text
JapaneseQuizApp/
├── index.html            # Main entry point / Home screen for quiz configuration
├── README.md             # Project documentation
├── tools/
│   └── gen/              # Deterministic data generation and test pipeline
├── mail-copies/
│   ├── index.html.txt      # All 31 .txt attachments live directly here
│   ├── README.md.txt
│   ├── rebuild-app.ps1.txt
│   ├── quiz.html.txt
│   ├── questionData_N1_nouns.js.txt
│   └── ...
└── app/
    ├── dictionary.html   # Vocabulary dictionary and search
    ├── kanjilist.html    # Searchable, paginated index of individual Kanji
    ├── kanjidetail.html  # Detailed view for individual Kanji characters
    ├── worddetail.html   # Detailed view for vocabulary words
    ├── quiz.html         # Quiz interface for Reading mode
    ├── quiz-meaning.html # Quiz interface for Reading + Meaning mode
    ├── stats.html        # User statistics and progress tracking
    ├── dataManager.js    # Handles asynchronous, chunked fetching of data modules
    ├── data/             # Dynamically loaded data chunks (15 .js banks; split by level and category)
    └── KanjiBank.js      # Main dataset for individual Kanji details
```

### Why the mail copies live in `mail-copies/`

**Do not delete the `.txt` files or this folder.** `mail-copies/` is a flat attachment set containing
32 `<original filename>.txt` copies: `index.html`, `README.md`, every `app/*.html` and `app/*.js`, every
`app/data/*.js`, `tools/rebuild-app.ps1`, plus `RESTORE-INSTRUCTIONS.md`. The **contents** of every copy are
base64 text, not raw HTML, JavaScript, or Markdown. This is deliberate: mail providers replace HTML/text attachment
payloads that they recognize with warning or replacement documents. Base64 contains no HTML tags or script signatures,
and survives ordinary CRLF or whitespace mangling. The restore script decodes each copy before writing exact bytes.
The single-file `tools/package.py` zip-and-base64 route is recommended for sending. Otherwise the flat copies can
be attached together; the restore script or manual placement table reconstructs the `app/` and `app/data/` layout.
See `mail-copies/RESTORE-INSTRUCTIONS.md` for use instructions. Verify with
`python3 tools/sync_mail_copies.py --check`; regenerate with `python3 tools/sync_mail_copies.py --write`.

---

## Data sources

Kanji readings and meanings in `app/KanjiBank.js` are derived from [KANJIDIC2](https://www.edrdg.org/kanjidic/kanjidic2.xml.gz), maintained by the Electronic Dictionary Research and Development Group (EDRDG). KANJIDIC2 is available under the [Creative Commons Attribution-ShareAlike 4.0 International license (CC BY-SA 4.0)](https://creativecommons.org/licenses/by-sa/4.0/).

## Technologies Used

- **HTML5**: Semantic markup for the application structure.
- **CSS3**: Vanilla CSS utilizing CSS Variables for the sepia theming, Flexbox for layouts, and custom animations.
- **JavaScript (Vanilla JS)**: All quiz logic, state management, and DOM manipulation are handled with pure JavaScript. No external frameworks are used, keeping the app lightweight and lightning-fast.

---

## How It Works

- **Data Management**: The app uses split, dynamically fetched Javascript chunks (inside `app/data/`) to load thousands of vocabulary words efficiently. `dataManager.js` handles loading only the required chunks via script injection to preserve memory and UI performance while maintaining local file system compatibility.
- **State passing**: Quiz configurations from `index.html` are passed to the quiz pages (`quiz.html` or `quiz-meaning.html`) via URL parameters (GET request).
- **Local Storage**: Your quiz statistics and progress are saved using the browser's `localStorage` API, allowing you to persist them between sessions without needing a backend server.

## Recreating the app

From a folder containing the mail-safe mirror, run:

```text
powershell -ExecutionPolicy Bypass -File .\rebuild-app.ps1
```

The restore script detects the flat layout, base64-decodes every `.txt` copy into exact bytes, and verifies restored files against `MANIFEST.txt`. `dist/` is published in the repo, so after changing app code or `index.html`, run `python3 tools/package.py --mail-set` and delete the superseded dist folder; the guard suite fails if you forget. After editing any page or shared script, run `python3 tools/stamp_assets.py --write` (the guard suite will fail if you forget); data chunks are covered by `DATA_VERSION`. For manual reconstruction, base64-decode each copy, strip `.txt` to recover the original filename, and place files according to `mail-copies/RESTORE-INSTRUCTIONS.md`; do not restore that delivery document into the app tree. The single-file `tools/package.py` route is recommended for email.

