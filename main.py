from fastapi import FastAPI, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
import easyocr
import fitz  # PyMuPDF
from pdf2image import convert_from_bytes
import tempfile
import re
from typing import Dict, Any, List

app = FastAPI()

# Allow CORS for frontend (Vite React runs on :5173 or :8080 usually)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8080", "http://localhost:5173", "*"],  
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize OCR reader
reader = easyocr.Reader(['en'])


# ---------- Parsing Function ----------
def parse_cbse_certificate(text: str) -> Dict[str, Any]:
    def safe_search(pattern: str, text: str, group: int = 1):
        match = re.search(pattern, text)
        return match.group(group).strip() if match else None

    data = {
        "candidate_name": safe_search(r"This is to certify that\s+(.*?)\n", text),
        "roll_number": safe_search(r"Roll No\.\s+(\d+)", text),
        "mother_name": safe_search(r"Mother's Name\s+(.*?)\n", text),
        "father_name": safe_search(r"Father's / Guardian's Name\s+(.*?)\n", text),
        "dob": safe_search(r"Date of Birth\s+(\d{2}/\d{2}/\d{4})", text),
        "school_name": safe_search(r"School\s+(.*?)\n", text),
        "exam_year": safe_search(r"SECONDARY SCHOOL EXAMINATION,\s+(\d{4})", text),
        "result_date": safe_search(r"Date of declaration of result\s*:\s*(\d{2}/\d{2}/\d{4})", text),
        "result_status": safe_search(r"RESULT:\s*(\w+)", text),
        "subjects": []
    }

    subject_pattern = re.compile(
        r"(\d{3})\s+([A-Z &\-\.]+)\s+(\d{2,3})\s+(\d{2,3})\s+(\d{2,3})\s+([A-Z ]+)\s+([A-Z0-9]+)"
    )
    for match in subject_pattern.finditer(text):
        data["subjects"].append({
            "subject_code": match.group(1),
            "subject_name": match.group(2).strip(),
            "theory": int(match.group(3)),
            "internal": int(match.group(4)),
            "total": int(match.group(5)),
            "total_in_words": match.group(6).strip(),
            "grade": match.group(7)
        })

    return data


# ---------- Verification Function ----------
def verify_certificate(parsed: Dict[str, Any]) -> Dict[str, Any]:
    checks = []

    # Example checks (for MVP)
    checks.append({"label": "Name Present", "passed": bool(parsed.get("candidate_name"))})
    checks.append({"label": "Valid Roll Number", "passed": bool(re.match(r"^\d{5,8}$", str(parsed.get("roll_number") or "")))})
    checks.append({"label": "DOB Format", "passed": bool(re.match(r"^\d{2}/\d{2}/\d{4}$", str(parsed.get("dob") or "")))})
    checks.append({"label": "School Name Present", "passed": bool(parsed.get("school_name"))})

    # Confidence score = percentage of passed checks
    total = len(checks)
    passed = sum(1 for c in checks if c["passed"])
    confidence = round((passed / total) * 100, 2) if total else 0

    # Status logic
    if confidence > 85:
        status = "valid"
        details = "Certificate verified successfully. All key parameters match expected formats."
    elif confidence > 60:
        status = "suspected"
        details = "Some parameters are missing or inconsistent. Manual verification recommended."
    else:
        status = "forged"
        details = "Multiple discrepancies found. Certificate appears invalid."

    return {
        "status": status,
        "confidence": confidence,
        "details": details,
        "checks": checks
    }


# ---------- Routes ----------
@app.get("/")
def root():
    return {"message": "OCR Backend is running 🚀"}


@app.post("/ocr")
async def ocr_file(file: UploadFile = File(...)):
    try:
        contents = await file.read()
        text_result: List[str] = []

        # If PDF
        if file.filename.lower().endswith(".pdf"):
            doc = fitz.open(stream=contents, filetype="pdf")
            for page in doc:
                text = page.get_text()
                if text.strip():
                    text_result.append(text)

            if not text_result:  # fallback to OCR on scanned PDFs
                images = convert_from_bytes(contents)
                for img in images:
                    temp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                    img.save(temp.name, "PNG")
                    result = reader.readtext(temp.name, detail=0)
                    text_result.extend(result)

        else:  # For images
            with tempfile.NamedTemporaryFile(delete=False) as temp:
                temp.write(contents)
                result = reader.readtext(temp.name, detail=0)
                text_result.extend(result)

        if not text_result:
            return {"error": "No text could be extracted from the file."}

        # Join text & parse
        full_text = "\n".join(text_result)
        parsed_data = parse_cbse_certificate(full_text)
        verification = verify_certificate(parsed_data)

        return {
            "verification": verification,  # ✅ frontend should use this
            "metadata": parsed_data,        # raw parsed fields (not shown to user directly)
            "raw_text": text_result[:20]    # limit raw text for debugging
        }

    except Exception as e:
        return {"error": str(e)}
