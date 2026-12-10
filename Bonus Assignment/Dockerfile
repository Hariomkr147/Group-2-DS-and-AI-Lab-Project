FROM node:24-bookworm-slim AS web
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html tsconfig.json vite.config.ts ./
COPY web ./web
RUN npm run build

FROM python:3.13-slim-bookworm
WORKDIR /app
RUN useradd --create-home --uid 1000 tutor
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY tutor ./tutor
COPY cloud/kaggle_pdf.py ./cloud/kaggle_pdf.py
COPY --from=web /build/dist ./dist
USER tutor
ENV TUTOR_INIT_SCHEMA=0 TUTOR_ENABLE_EDITOR=0 PYTHONUNBUFFERED=1
EXPOSE 7860
CMD ["uvicorn", "tutor.api:app", "--host", "0.0.0.0", "--port", "7860"]
