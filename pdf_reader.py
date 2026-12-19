from pypdf import PdfReader

def extract_pdf_text(path):
    reader = PdfReader(str(path))
    chunks = []
    for page in reader.pages:
        chunks.append(page.extract_text() or '')
    return '\n'.join(chunks)
    
