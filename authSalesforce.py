import os
from flask import render_template
import requests
import logging
from simple_salesforce import Salesforce
from urllib.parse import quote


# Salesforce configuration - use environment variables
CLIENT_ID = os.environ.get('SALESFORCE_CLIENT_ID', 'your_client_id')
CLIENT_SECRET = os.environ.get('SALESFORCE_CLIENT_SECRET', 'your_client_secret')
GRANT_TYPE = os.environ.get('SALESFORCE_GRANT_TYPE', 'client_credentials')
TOKEN_URL = os.environ.get('SALESFORCE_TOKEN_URL', 'https://your-instance.salesforce.com/services/oauth2/token')
SF_INSTANCE_URL = os.environ.get('SALESFORCE_INSTANCE_URL', 'https://your-instance.salesforce.com')


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE_DIR, 'app.log')

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] - %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler()
    ]
)


def getOauthToken():
    """
    Recupero Token di autorizzazione ricevuto da salesforce 
    ARGS:
        authorization_code(str): Il codice di autorizzazione ricevuto sopo il reindirizzamento.
        
    Returns:
        dict: Un dizionario contenente 'access_token', 'instance_url', 'refresh_token', 'id' e altri campi.
    """
    data = {
        'grant_type': GRANT_TYPE,
        'client_id': CLIENT_ID,
        'client_secret': CLIENT_SECRET
    }
    
    headers = {
        'Content-Type':'application/x-www-form-urlencoded'
    }
    
    try:
        response = requests.post(TOKEN_URL, data=data, headers=headers)
        logging.debug(f'REQUEST:{requests}')
        logging.debug(response)
        response.raise_for_status() #PER SOLLEVARE ECCEZZIONI PER CODICE 4xx/5xx
        token_info = response.json()
        print('Scambio token riuscito')
        return token_info
    except requests.exceptions.RequestException as e:
        print(f'Errore durante lo scambio del token: {e}')
        if response and response.content:
            print(f'Dettagli errore: {response.json()}')
        return None


def getAccount(token, p_iva_list, typeOfUpdate):
    """
    Recupera Account da Salesforce in modo robusto, dividendo una grande lista 
    di P.IVA in chunk e usando l'API Composite (POST) per ogni chunk.
    Restituisce due liste: 'updated' (già aggiornati) e 'to_update' (da aggiornare).
    """
    if not p_iva_list:
        return {"updated": [], "to_update": []}

    logging.info(f'Inizio recupero batch per {len(p_iva_list)} P.Iva in chunks.')
    
    all_records = []
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json'
    }
    sf_url = f'{SF_INSTANCE_URL}/services/data/v60.0/composite/batch/'
    
    for i in range(0, len(p_iva_list), chunk_size):
        chunk = p_iva_list[i:i + chunk_size]
        logging.debug(f"Elaborazione chunk {int(i/chunk_size) + 1} con {len(chunk)} record.")
        
        # La query prende TUTTI i record con le PIVA del chunk
        p_iva_string = "('" + "','".join(chunk) + "')"
        query = f"SELECT Id, P_Iva__c, Stato_intermediario__c, Status_Astoi__c FROM Account WHERE P_Iva__c IN {p_iva_string}"

        body = {
            "batchRequests": [
                {
                    "method": "GET",
                    "url": f"/services/data/v60.0/query/?q={quote(query)}"
                }
            ]
        }

        try:
            sf_response = requests.post(url=sf_url, headers=headers, json=body)
            sf_response.raise_for_status()
            sf_data = sf_response.json()

            if sf_data.get('hasErrors'):
                logging.error(f'Il chunk ha restituito errori: {sf_data}')
                continue

            query_result = sf_data['results'][0]
            if query_result['statusCode'] == 200:
                records_from_chunk = query_result['result']['records']
                all_records.extend(records_from_chunk)
                logging.info(f"Recuperati {len(records_from_chunk)} record. Totale finora: {len(all_records)}.")
            else:
                logging.error(f"La sub-richiesta di query per il chunk è fallita: {query_result}")

        except requests.exceptions.RequestException as e:
            logging.error(f'ERRORE DURANTE LA CHIAMATA COMPOSITE per un chunk: {e}')
            if 'sf_response' in locals() and sf_response.text:
                logging.error(f'Dettagli errore da Salesforce: {sf_response.text}')

    # Suddividi i record in già aggiornati e da aggiornare
    updated = []
    to_update = []

    for record in all_records:
        current_status = str(record.get('Status_Astoi__c', '')).strip()
        expected_status = typeOfUpdate.strip()
        
        if current_status == expected_status:
            updated.append(record)
        else:
            to_update.append(record)

    logging.info(f"Recupero completato. Trovati: {len(all_records)}, Già aggiornati: {len(updated)}, Da aggiornare: {len(to_update)}")

    return {
        "updated": updated,
        "to_update": to_update
    }


            

def _update_accounts_batch(token, id_list, payload):
    """
    Funzione helper interna per aggiornare record Account in lotti (chunks)
    usando l'API Composite (Batch).
    """
    logging.debug(f'INIZIO AGGIORNAMENTO BATCH per {len(id_list)} record con payload: {payload}')
    
    headers = {
        'Authorization': f"Bearer {token}",
        'Content-Type': 'application/json'
    }
    sf_url = f'{SF_INSTANCE_URL}/services/data/v60.0/composite/batch/'
    
    updated_count = 0
    errors = []
    chunk_size = 5  # Limite massimo di Salesforce per l'API batch
    
    # Dividi la id_list in "chunks" (lotti) da 25
    for i in range(0, len(id_list), chunk_size):
        chunk = id_list[i:i + chunk_size]
        batch_requests = []
        
        # 1. Costruisci la lista di sotto-richieste per questo chunk
        for record_id in chunk:
            sub_request = {
                "method": "PATCH",
                "url": f"/services/data/v60.0/sobjects/Account/{record_id}",
                "richInput": payload  # 'richInput' è usato per passare il corpo JSON in un PATCH
            }
            batch_requests.append(sub_request)
        
        # 2. Costruisci il corpo della richiesta batch principale
        body = {"batchRequests": batch_requests}
        
        try:
            # 3. Esegui la chiamata POST singola per l'intero chunk
            sf_response = requests.post(url=sf_url, headers=headers, json=body)
            sf_response.raise_for_status()
            
            response_data = sf_response.json()
            
            # 4. Analizza i risultati per questo chunk
            if response_data.get('hasErrors'):
                logging.warning(f"Chunk BATCH ha restituito errori. Analisi in corso...")
                
                # --- MODIFICA 2: Come processiamo i risultati ---
                # Usiamo 'enumerate' per far corrispondere l'indice della risposta
                # all'indice dell'ID nel nostro 'chunk' originale.
                for index, result in enumerate(response_data['results']):
                    # 204 = Success (No Content) per un PATCH
                    if result['statusCode'] == 204:
                        updated_count += 1
                    else:
                        # ERRORE: Estraiamo l'ID e il messaggio
                        
                        # Troviamo l'ID fallito usando l'indice
                        failed_record_id = chunk[index] 
                        
                        # Estraiamo il messaggio di errore (che è in una lista)
                        error_details_list = result.get('result', [])
                        error_message = "Errore sconosciuto nel chunk" # Default
                        
                        if isinstance(error_details_list, list) and len(error_details_list) > 0:
                            first_error = error_details_list[0]
                            if isinstance(first_error, dict):
                                error_message = first_error.get('message', str(first_error))
                        
                        logging.error(f"Errore in sotto-richiesta per ID {failed_record_id}: {error_message}")
                        
                        # --- MODIFICA 3: Formato dell'errore ---
                        # Aggiungiamo il dizionario che app.py si aspetta
                        errors.append({
                            "id": failed_record_id,
                            "message": error_message
                        })
                        # --- Fine Modifiche 2 e 3 ---
                        
            else:
                # Nessun errore nel chunk, tutti i {len(chunk)} record sono stati aggiornati
                updated_count += len(chunk)
                
        except requests.exceptions.RequestException as e:
            logging.error(f'ERRORE CRITICO CHIAMATA BATCH: {e}')
            if 'sf_response' in locals() and sf_response.text:
                 logging.error(f'Dettagli errore: {sf_response.text}')
            
            # Aggiungi un errore generico per tutti gli ID in questo chunk fallito
            for record_id in chunk:
                errors.append({
                    "id": record_id,
                    "message": f"Intero chunk fallito: {str(e)}"
                })
    
    logging.debug(f"Aggiornamento BATCH completato. Record aggiornati: {updated_count}. Errori: {len(errors)}.")
    return {"updated": updated_count, "errors": errors}

# ===================================================================
# FUNZIONI ORIGINALI AGGIORNATE PER USARE IL BATCH
# ===================================================================
    
def updateAccountsNoCompliant(token, id_list):
    """
    Aggiorna gli Account (NON Compliant) in batch.
    """
    logging.debug(f'Avvio aggiornamento BATCH per {len(id_list)} record NON COMPLIANT.')
    payload = {
        'Status_Astoi__c': "No Compliant"
    }
    return _update_accounts_batch(token, id_list, payload)
    
    
def updateAccountsCompliant(token, id_list):
    """
    Aggiorna gli Account (Compliant) in batch.
    """
    logging.debug(f'Avvio aggiornamento BATCH per {len(id_list)} record COMPLIANT.')
    payload = {
        'Status_Astoi__c': "Compliant"
    }
    return _update_accounts_batch(token, id_list, payload)
            