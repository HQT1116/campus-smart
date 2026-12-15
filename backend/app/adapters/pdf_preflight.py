"""Isolated PDF container validation. Emits codes, never PDF text or paths."""
import json
import sys


def main():
    try:
        from pypdf import PdfReader
        reader = PdfReader(sys.argv[1], strict=True)
        if reader.is_encrypted:
            result = {'error': 'PDF_ENCRYPTED'}
        else:
            count = len(reader.pages)
            result = {'page_count': count} if 0 < count <= 200 else {'error': 'DOCUMENT_LIMIT_EXCEEDED'}
    except Exception:
        result = {'error': 'PDF_INVALID'}
    print(json.dumps(result))


if __name__ == '__main__':
    main()
