FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV DELAYLENS_DATA=/app/data
EXPOSE 8990
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8990"]
