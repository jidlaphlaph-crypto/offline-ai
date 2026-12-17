import sqlite3, pathlib, re
from pypdf import PdfReader

db = sqlite3.connect(r"C:\ai\index.db")
db.execute("DROP TABLE IF EXISTS chunks")
db.execute("CREATE VIRTUAL TABLE chunks USING fts5(body, path)")

for p in pathlib.Path(r"C:\ai\docs").rglob("*"):
    ext = p.suffix.lower()
    text = ""
    if ext in {".md", ".txt", ".html", ".py"}:
        text = p.read_text(errors="ignore")
    elif ext == ".pdf":
        reader = PdfReader(str(p))
        text = " ".join(page.extract_text() or "" for page in reader.pages)
    else:
        continue

    clean_text = re.sub(r"\s+", " ", text).strip()
    for i in range(0, len(text), 1200):
        db.execute("INSERT INTO chunks VALUES (?, ?)", (clean_text[i:i+1400], p.name))

db.commit()
print("Index updated successfully.")
