# ASTOI-second

Flask web application for uploading anagrafiche (business records) to Salesforce.

## Description

This application provides a web interface to upload Excel/CSV files containing business information (P.IVA - Italian tax IDs) and synchronize them with Salesforce CRM.

## Features

- Upload Excel (.xlsx, .xls) or CSV files
- Search accounts in Salesforce by P.IVA
- Batch update account status (Compliant / Non-Compliant)
- Download results as CSV

## Requirements

- Python 3.8+
- See `requirements.txt` for dependencies

## Installation

1. Clone the repository
2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and configure:
   ```
   cp .env.example .env
   ```

## Configuration

Edit `.env` file with your Salesforce credentials:

```env
# Flask
SECRET_KEY=your_secret_key_here

# Salesforce
SALESFORCE_CLIENT_ID=your_client_id
SALESFORCE_CLIENT_SECRET=your_client_secret
SALESFORCE_GRANT_TYPE=client_credentials
SALESFORCE_TOKEN_URL=https://your-instance.salesforce.com/services/oauth2/token
SALESFORCE_INSTANCE_URL=https://your-instance.salesforce.com
```

## Usage

Run the application:
```
python app.py
```

Open browser at: `http://127.0.0.1:5000`

## Project Structure

```
ASTOI-second/
├── app.py                 # Main Flask application
├── authSalesforce.py      # Salesforce authentication and API calls
├── templates/             # HTML templates
│   ├── index.html
│   └── results.html
├── requirements.txt       # Python dependencies
├── .env.example          # Environment variables template
└── .gitignore
```

## License

[Your License Here]
