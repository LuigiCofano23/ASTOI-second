import os
import json
import logging
import requests
from datetime import datetime
from flask import Flask, Response, redirect, render_template, session, flash,request,url_for
from flask_session import Session
import pandas as pd
import io
import csv
import webbrowser

from authSalesforce import getAccount, getOauthToken, updateAccountsCompliant, updateAccountsNoCompliant

# --- CONFIGURAZIONE ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

logging.basicConfig(
    level = logging.DEBUG,
    format = "%(asctime)s [%(levelname)s] - %(message)s",
    handlers = [
        logging.FileHandler('app.log'),
        logging.StreamHandler()
    ]
)

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'your_secret_key_here')

# CONFIGURA LA SESSIONE SERVER-SIDE
app.config["SESSION_PERMANENT"] = False
app.config["SESSION_TYPE"] = "filesystem"
Session(app)

# --- LOGICA DI ELABORAZIONE RIUTILIZZABILE ---
def process_file_upload(request, is_compliant: bool):
    """
    Funzione helper che elabora il file caricato, estrae i dati e li invia a Salesforce.
    """
    # Pulisce la sessione precedente all'inizio di ogni caricamento
    session.pop('updated_records_data', None)
    session.pop('not_found_pivas_data', None)
    session.pop('already_updated_records_data', None)
    
    file = request.files.get('excel_file')
    column_name_input = request.form.get('column_name', 'P.IVA')
    typeOfUpdate = ""

    upload_type = "Compliant" if is_compliant else "Non Compliant"

    if not file or not file.filename:
        flash('ERRORE: Campo del file non trovato o file non selezionato.', 'danger')
        return redirect(url_for('index'))

    try:
        filename = file.filename
        filename_lower = filename.lower()
        if is_compliant:
            typeOfUpdate = 'Compliant'
            if 'compliant' not in filename_lower or 'no-compliant' in filename_lower:
                flash(f"ERRORE: Il file caricato non è coerente come: 'Caricamento Anagrafiche {upload_type}'.", 'danger')
                return redirect(url_for('index'))
        else:
            typeOfUpdate = 'No Compliant'
            if 'no compliant' not in filename_lower and 'no-compliant' not in filename_lower:
                flash(f"ERRORE: Il file caricato non è coerente come: 'Caricamento Anagrafiche {upload_type}'.", 'danger')
                return redirect(url_for('index'))
        
        # Lettura file
        if filename.endswith('.csv'):
            try:
                df = pd.read_csv(file, sep=',')
                if len(df.columns) == 1:
                    file.seek(0)
                    df = pd.read_csv(file, sep=';')
            except Exception:
                file.seek(0)
                df = pd.read_csv(file, sep=';')
        elif filename.endswith(('.xlsx', '.xls')):
            df = pd.read_excel(file, engine='openpyxl')
        else:
            flash('Formato file non supportato. Caricare un file .xlsx, .xls o .csv', 'danger')
            return redirect(url_for('index'))

        df.columns = df.columns.str.strip()
        
        found_column = None
        for col in df.columns:
            if col.lower() == column_name_input.strip().lower():
                found_column = col
                break

        if found_column is None:
            flash(f"Errore: La colonna '{column_name_input}' non è stata trovata.", 'danger')
            flash(f"Colonne disponibili nel file: {list(df.columns)}", 'info')
            return redirect(url_for('index'))
        
        # Pulisce i dati e li converte in lista di stringhe
        column_data = df[found_column].dropna().astype(str).str.replace(r'\.0$', '', regex=True).tolist()
        
        logging.info(f"Inizio elaborazione per {len(column_data)} record ({upload_type}).")
        
        token = getOauthToken()
        if not token or "access_token" not in token:
            flash("Errore di autenticazione con Salesforce.", 'danger')
            return redirect(url_for('index'))
            
        access_token = token.get("access_token")
        salesforce_data = getAccount(access_token, column_data, typeOfUpdate)

        # INIZIALIZZA SEMPRE LE VARIABILI PRIMA DI USARLE
        found_pivas_set = set()
        already_updated_records = []
        to_update_records = []
        salesforce_results = []
        not_found_pivas = []

        if salesforce_data is None:
            flash("Errore critico durante il recupero dati da Salesforce. Controllare i log.", "danger")
            not_found_pivas = column_data
        else:
            if isinstance(salesforce_data, dict):
                for key, value in salesforce_data.items():
                    if isinstance(value, list):
                        salesforce_results.extend(value)
                logging.info(f"Unite {len(salesforce_data.keys())} liste da Salesforce in {len(salesforce_results)} record totali.")
            elif isinstance(salesforce_data, list):
                salesforce_results = salesforce_data
            else:
                logging.error(f"Formato dati inatteso da getAccount: {type(salesforce_data)}")
                
            # Filtra solo dizionari
            filtered_results = []
            for r in salesforce_results:
                if isinstance(r, dict):
                    filtered_results.append(r)
                else:
                    logging.warning(f"Record inatteso (non dict): {r}")
            salesforce_results = filtered_results
            
            # Normalizzazione PIVA
            normalized_column_data = [str(piva).strip().replace('.0', '') for piva in column_data]
            column_data_set = set(normalized_column_data)

            for record in salesforce_results:
                p_iva_norm = str(record.get('P_IVA__c'))
                found_pivas_set.add(p_iva_norm)
                if record.get('Status_Astoi__c') == typeOfUpdate:
                    already_updated_records.append(record)
                else:
                    to_update_records.append(record)
                    
            not_found_pivas = sorted(list(column_data_set - found_pivas_set))
            logging.debug(f'Trovati {len(found_pivas_set)} P.IVA uniche in Salesforce. Su un totale di {len(column_data_set)} P.IVA caricate. Non trovate:{len(not_found_pivas)}')
            logging.debug(not_found_pivas)

        # Esegui update solo su quelli che non sono già aggiornati
        update_status = {"updated": 0, "errors": []}
        if to_update_records:
            id_list_to_update = [rec['Id'] for rec in to_update_records]
            if is_compliant:
                update_status = updateAccountsCompliant(access_token, id_list_to_update)
            else:
                update_status = updateAccountsNoCompliant(access_token, id_list_to_update)

        logging.debug(f'Column Data --> {column_data}')
        logging.debug(f'found_pivas_set --> {found_pivas_set}')

        # Salva in sessione
        session['updated_records_data'] = to_update_records
        session['already_updated_records_data'] = already_updated_records
        session['not_found_pivas_data'] = not_found_pivas

        total_already_updated = len(already_updated_records)
        total_to_update = len(to_update_records)
        total_not_found = len(not_found_pivas)
        
        unique_input_pivas = len(column_data_set)
        duplicate_input_pivas = len(column_data) - unique_input_pivas

        logging.info(f"RIEPILOGO FINALE: Trovati={total_already_updated + total_to_update}, Già aggiornati={total_already_updated}, "
                     f"Da aggiornare={total_to_update}, Non trovati={total_not_found}")

        # --- MODIFICA: ESTRAI E ARRICCHISCI GLI ERRORI ---
        
        # 1. Creiamo una mappa ID -> P.IVA per una ricerca rapida
        #    Usiamo la lista dei record che abbiamo tentato di aggiornare.
        id_to_piva_map = {rec['Id']: rec.get('P_Iva__c', 'N/A') for rec in to_update_records}

        # 2. Processiamo la lista di errori
        update_errors_with_info = []
        raw_errors_list = update_status.get('errors', [])
        
        for error_detail in raw_errors_list:
            # ASSUMIAMO CHE 'error_detail' SIA UN DIZIONARIO COME:
            # {"id": "001xxx...", "message": "Testo errore..."}
            
            record_id = error_detail.get('id', None) # <-- 'id' DEVE essere restituito da updateAccountsCompliant
            error_msg = error_detail.get('message', str(error_detail)) # <-- 'message' o il fallback
            
            if record_id:
                # Troviamo la P.IVA corrispondente all'ID
                p_iva = id_to_piva_map.get(record_id, 'P.IVA non trovata in lista')
                
                update_errors_with_info.append({
                    "Id": record_id,
                    "P_Iva__c": p_iva,
                    "Message": error_msg
                })
            else:
                # Fallback se 'updateAccountsCompliant' non è stato modificato
                update_errors_with_info.append({
                    "Id": "Sconosciuto",
                    "P_Iva__c": "Sconosciuta",
                    "Message": error_msg
                })
        # --- FINE MODIFICA ---
        
        session['error-update'] = update_errors_with_info

        return render_template('results.html',
                               filename=filename,
                               upload_type=upload_type,
                               total_records=len(column_data),
                               unique_input_pivas=unique_input_pivas,
                               duplicate_input_pivas=duplicate_input_pivas,
                               found_records=total_already_updated + total_to_update,
                               not_found_records=len(column_data_set)-len(found_pivas_set),
                               already_updated_records=total_already_updated,
                               updated_count=update_status.get('updated', 0),
                               updated_records=to_update_records,
                               already_updated_records_list=already_updated_records,
                               not_found_pivas=not_found_pivas,
                               update_errors=update_errors_with_info  # <-- Passiamo la lista arricchita
        )

    except Exception as e:
        logging.error(f"Errore durante l'elaborazione del file: {e}", exc_info=True)
        flash(f"Si è verificato un errore: {e}", "danger")
        return redirect(url_for('index'))

# --- ROUTE ---

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/upload-non-compliant', methods=['POST'])
def upload_non_compliant():
    return process_file_upload(request, is_compliant=False)

@app.route('/upload-compliant', methods=['POST'])
def upload_compliant():
    return process_file_upload(request, is_compliant=True)

@app.route('/download-csv')
def download_csv():
    updated_records = session.get('updated_records_data', [])
    if not updated_records:
        flash("Nessun dato sui record aggiornati disponibile da esportare.", 'warning')
        return redirect(url_for('index'))

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID_Salesforce', 'P_IVA'])

    for record in updated_records:
        writer.writerow([record.get('Id'), record.get('P_Iva__c')])

    response = Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={"Content-Disposition": "attachment;filename=record_aggiornati.csv"}
    )
    return response

@app.route('/download-not-found-csv')
def download_not_found_csv():
    not_found_pivas = session.get('not_found_pivas_data', [])
    if not not_found_pivas:
        flash("Nessun dato sui record non trovati disponibile da esportare.", 'warning')
        return redirect(request.referrer or url_for('index'))

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['P_IVA_Non_Trovata'])
    for p_iva in not_found_pivas:
        writer.writerow([p_iva])

    response = Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={"Content-Disposition": "attachment;filename=p_iva_non_trovate.csv"}
    )
    return response

@app.route('/download-already-updated-csv')
def download_already_updated_csv():
    already_updated = session.get('already_updated_records_data', [])
    if not already_updated:
        flash("Nessun dato sui record già aggiornati disponibile da esportare.", 'warning')
        return redirect(request.referrer or url_for('index'))

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID_Salesforce', 'P_IVA'])

    for record in already_updated:
        writer.writerow([record.get('Id'), record.get('P_Iva__c')])

    response = Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={"Content-Disposition": "attachment;filename=record_gia_aggiornati.csv"}
    )
    return response

@app.route('/download-error-csv')
def download_error_csv():
    error_update = session.get('error-update')
    if not error_update:
        flash("Nessun errore ricevuto dall'update")
        return redirect(request.referrer or url_for('index'))

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Id'])
    
    for record in error_update:
        writer.writerow([record.get('Id')])
        
    response = Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={"Contect-Disposition": "attachment;filename=record_in_errore.csv"}
    )
    return response
    
    
# --- AVVIO APP ---
if __name__ == "__main__":
    logging.info("Server Flask in partenza...")
    webbrowser.open_new('http://127.0.0.1:5000')
    app.run(host="0.0.0.0", port=5000, debug=True)