FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
RUN pip install --no-cache-dir \
    "numpy>=2.0" "scipy>=1.13" \
    "alembic>=1.14" "fastapi>=0.115" "psycopg[binary]>=3.2" \
    "python-multipart>=0.0.20" "python-dotenv>=1.0" \
    "sqlalchemy>=2.0" "uvicorn[standard]>=0.34" "XlsxWriter>=3.2" \
    "xlrd>=2.0.1,<3" "openpyxl>=3.1,<4"
COPY src ./src
RUN pip install --no-cache-dir --no-deps .

EXPOSE 8010

CMD ["uvicorn", "pgss.web.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8010"]
