# paperless-edoc

Custom parser for Paperless-ngx that adds support for Latvian `.edoc` files (ASiC-E containers with XAdES signatures).

## What it does

- Preserves the original `.edoc` file as-is
- Extracts documents (PDF, images, etc.) from the archive
- OCRs and merges all documents into a single PDF/A (archive version)
- Generates a thumbnail from the first document
- Extracts signer name and signing date from XAdES signatures

## Setup

### 1. Copy files to the server

Place `paperless_edoc/` and `docker-compose.override.yml` next to your existing Paperless-ngx `docker-compose.yml`:

```
/path/to/paperless/
├── docker-compose.yml              # existing Paperless-ngx
├── docker-compose.override.yml     # from this repo
└── paperless_edoc/
    ├── __init__.py
    ├── apps.py
    ├── signals.py
    └── parsers.py
```

### 2. Restart Paperless-ngx

```bash
cd /path/to/paperless
docker compose down && docker compose up -d
```

Docker Compose automatically picks up `docker-compose.override.yml` and mounts the parser into the container.

### 3. Upload an .edoc file

Use the web interface or drop the file into the consume folder. Paperless will recognize the `.edoc` format and process it with this parser.

## Gotenberg (optional)

If your `.edoc` files contain non-PDF/image documents (DOCX, ODT, etc.), enable Gotenberg in your Paperless-ngx setup so those files can be converted to PDF. PDF and image documents work without Gotenberg.
