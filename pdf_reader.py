from pypdf import PdfReader

def extract_pdf_pages(path, max_pages=500):
    reader=PdfReader(str(path))
    if reader.is_encrypted:
        try: reader.decrypt('')
        except Exception: raise ValueError('Password-protected PDF hai; unlocked PDF upload karo.')
    pages=[]
    for i,page in enumerate(reader.pages[:max_pages],1):
        text=page.extract_text() or ''
        pages.append((i,text))
    return pages,len(reader.pages)


def extract_image_ocr(path):
    """Optional OCR for image uploads; requires pytesseract plus system Tesseract binary."""
    try:
        from PIL import Image
        import pytesseract
        return pytesseract.image_to_string(Image.open(path))
    except Exception as exc:
        raise RuntimeError('OCR available nahi hai. Render image par Tesseract runtime install hona chahiye. '+str(exc)[:160])

def extract_pdf_pages_with_ocr(path, max_pages=300):
    pages,total=extract_pdf_pages(path,max_pages=max_pages)
    if not any(t.strip() for _,t in pages):
        try:
            import fitz
            from PIL import Image
            import pytesseract
            doc=fitz.open(str(path)); out=[]
            for i,page in enumerate(doc[:max_pages],1):
                pix=page.get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False)
                img=Image.frombytes('RGB',[pix.width,pix.height],pix.samples)
                out.append((i,pytesseract.image_to_string(img)))
            pages=out
        except Exception:
            pass
    return pages,total
