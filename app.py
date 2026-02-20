import sys
import os
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import mysql.connector
from datetime import datetime
import pandas as pd
from werkzeug.utils import secure_filename

app = Flask(__name__)
CORS(app)

# --- CONFIGURATION ---
db_config = {
    'user': 'root',
    'password': '',  # Update with your password
    'host': '127.0.0.1',
    'port': 3307,    # Common XAMPP port, change to 3306 if needed
    'database': 'psa_gatepass_db'
}

# Upload Folder Configuration
UPLOAD_FOLDER = 'uploads'
ALLOWED_EXTENSIONS = {'txt', 'pdf', 'png', 'jpg', 'jpeg', 'gif'}
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Ensure upload directory exists
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

def get_db_connection():
    return mysql.connector.connect(**db_config)

def log_activity(cursor, email, action, details):
    try:
        query = "INSERT INTO activity_logs (user_email, action, details, timestamp) VALUES (%s, %s, %s, NOW())"
        cursor.execute(query, (email, action, details))
    except Exception as e:
        print(f"Log Error: {e}")

# --- ROUTES ---

@app.route('/', methods=['GET'])
def home():
    try:
        conn = get_db_connection()
        conn.close()
        return "✅ Server is running and DB is connected."
    except Exception as e:
        return f"⚠️ Server running, but DB Error: {str(e)}"

# Serve Uploaded Files
@app.route('/uploads/<name>')
def download_file(name):
    return send_from_directory(app.config["UPLOAD_FOLDER"], name)

@app.route('/api/login', methods=['POST'])
def login():
    try:
        data = request.json
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        cursor.execute("SELECT * FROM users WHERE email = %s", (data.get('email'),))
        user = cursor.fetchone()
        
        if not user or user['password'] != data.get('password'):
            return jsonify({"success": False, "message": "Invalid credentials."})
            
        if user['status'] == 'pending':
            return jsonify({"success": False, "message": "Account pending approval."})
            
        log_activity(cursor, user['email'], "LOGIN", "User logged in")
        conn.commit()
        return jsonify({"success": True, "user": user})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/signup', methods=['POST'])
def signup():
    try:
        data = request.json
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Check existing
        cursor.execute("SELECT id FROM users WHERE email = %s", (data['email'],))
        if cursor.fetchone():
            return jsonify({"success": False, "message": "Email already exists."})

        # Auto-Admin for first user
        cursor.execute("SELECT count(*) FROM users")
        is_first = cursor.fetchone()[0] == 0
        role, status = ('admin', 'approved') if is_first else ('user', 'pending')

        cursor.execute(
            "INSERT INTO users (name, email, password, role, status) VALUES (%s, %s, %s, %s, %s)",
            (data['name'], data['email'], data['password'], role, status)
        )
        conn.commit()
        
        msg = "First account created as ADMIN!" if is_first else "Account created! Wait for admin approval."
        return jsonify({"success": True, "message": msg})

    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/users', methods=['GET'])
def get_users():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT name, email, role, status FROM users")
        users = cursor.fetchall()
        return jsonify(users)
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/users/update', methods=['POST'])
def update_user_status():
    try:
        data = request.json
        conn = get_db_connection()
        cursor = conn.cursor()
        
        if data['action'] == 'approve':
            cursor.execute("UPDATE users SET status = 'approved' WHERE email = %s", (data['email'],))
        elif data['action'] == 'reject':
            cursor.execute("DELETE FROM users WHERE email = %s", (data['email'],))
            
        conn.commit()
        return jsonify({"success": True})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/inventory', methods=['GET'])
def get_inventory():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM inventory")
        items = cursor.fetchall()
        return jsonify(items)
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/save-gatepass', methods=['POST'])
def save_gatepass():
    try:
        data = request.json
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Get Admin ID
        cursor.execute("SELECT id FROM users WHERE email = %s", (data.get('adminEmail'),))
        res = cursor.fetchone()
        admin_id = res[0] if res else 1

        # Insert Transaction
        sql_head = """INSERT INTO transactions 
                      (unique_id, borrower_name, project, destination, guard_out, date_out, est_return_date, remarks, created_by, status)
                      VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""
        val_head = (data['uniqueId'], data['borrower'], data['project'], data['destination'], 
                    data.get('guard'), data['issueDate'], data['returnDate'], data['remarks'], admin_id, data['status'])
        cursor.execute(sql_head, val_head)
        trans_id = cursor.lastrowid
        
        # Insert Items & Update Inventory
        for item in data['items']:
            cursor.execute("SELECT id FROM inventory WHERE serial_number = %s", (item['serial'],))
            inv = cursor.fetchone()
            if inv:
                cursor.execute("INSERT INTO transaction_items (transaction_id, inventory_id, accessories) VALUES (%s, %s, %s)", 
                               (trans_id, inv[0], item['accessories']))
                
                # If pass is approved/active, lock the item
                if data['status'] in ['Approved', 'Borrowed']:
                    cursor.execute("UPDATE inventory SET status = 'Borrowed' WHERE id = %s", (inv[0],))
        
        log_activity(cursor, data.get('adminEmail'), "CREATE_PASS", f"Created {data['uniqueId']}")
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        if 'conn' in locals(): conn.rollback()
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/gatepasses', methods=['GET'])
def get_gatepasses():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        # Join query to get flattened data (Added release_proof_file)
        query = """
            SELECT t.unique_id, t.borrower_name, t.project, t.destination, t.date_out, 
                   t.est_return_date, t.actual_return_date, t.remarks, t.guard_in, t.guard_out,
                   t.return_remarks, t.status, t.return_proof_file, t.release_proof_file,
                   i.serial_number, i.asset_no, i.property_number, i.equipment_type, 
                   ti.accessories
            FROM transactions t
            LEFT JOIN transaction_items ti ON t.id = ti.transaction_id
            LEFT JOIN inventory i ON ti.inventory_id = i.id
            ORDER BY t.date_out DESC
        """
        cursor.execute(query)
        rows = cursor.fetchall()
        
        # Group items by transaction if needed, but the frontend handles flattening
        formatted = []
        for r in rows:
            formatted.append({
                "uniqueId": r['unique_id'],
                "borrower": r['borrower_name'],
                "description": r['equipment_type'],
                "accessories": r['accessories'],
                "serial": r['serial_number'],
                "asset": r['asset_no'],
                "property_number": r['property_number'],
                "destination": r['destination'],
                "project": r['project'],
                "issueDate": str(r['date_out']),
                "returnDate": str(r['est_return_date']),
                "actualReturnDate": str(r['actual_return_date']) if r['actual_return_date'] else None,
                "remarks": r['remarks'],
                "status": r['status'] if r['status'] else ('Returned' if r['actual_return_date'] else 'Borrowed'),
                "guardOut": r.get('guard_out'),
                "guardIn": r.get('guard_in'),
                "returnProof": r.get('return_proof_file'),
                "releaseProof": r.get('release_proof_file')
            })
        return jsonify(formatted)
    except Exception as e:
        print(e)
        return jsonify([])
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/gatepass/update-status', methods=['POST'])
def update_gatepass_status():
    try:
        data = request.json
        conn = get_db_connection()
        cursor = conn.cursor()
        
        unique_id = data.get('uniqueId')
        new_status = data.get('status') # 'Approved', 'Rejected', 'Borrowed'
        guard_out = data.get('guardOut')

        # Update guard_out if provided (during Releasing step)
        if guard_out:
            cursor.execute("UPDATE transactions SET status = %s, guard_out = %s WHERE unique_id = %s", (new_status, guard_out, unique_id))
        else:
            cursor.execute("UPDATE transactions SET status = %s WHERE unique_id = %s", (new_status, unique_id))
        
        # If Approved or Borrowed, mark items as Borrowed
        if new_status in ['Approved', 'Borrowed']:
            # Find inventory IDs linked to this transaction
            cursor.execute("""
                SELECT inventory_id FROM transaction_items ti 
                JOIN transactions t ON ti.transaction_id = t.id 
                WHERE t.unique_id = %s
            """, (unique_id,))
            items = cursor.fetchall()
            for item in items:
                cursor.execute("UPDATE inventory SET status = 'Borrowed' WHERE id = %s", (item[0],))
        
        # If Rejected, free items up (just in case)
        elif new_status == 'Rejected':
             cursor.execute("""
                SELECT inventory_id FROM transaction_items ti 
                JOIN transactions t ON ti.transaction_id = t.id 
                WHERE t.unique_id = %s
            """, (unique_id,))
             items = cursor.fetchall()
             for item in items:
                cursor.execute("UPDATE inventory SET status = 'Available' WHERE id = %s", (item[0],))

        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/release-gatepass', methods=['POST'])
def release_gatepass():
    try:
        unique_id = request.form.get('uniqueId')
        guard_out = request.form.get('guardOut')
        
        # Handle File Upload
        file = request.files.get('proofFile')
        if not file:
            return jsonify({"success": False, "message": "Proof of release file is required."})

        filename = secure_filename(file.filename)
        # Create a unique filename to prevent overwrites
        save_name = f"REL_{unique_id}_{filename}"
        file.save(os.path.join(app.config['UPLOAD_FOLDER'], save_name))

        conn = get_db_connection()
        cursor = conn.cursor()
        
        # IMPORTANT: Make sure to run SQL: ALTER TABLE transactions ADD COLUMN release_proof_file VARCHAR(255);
        sql_update = """UPDATE transactions SET status = 'Borrowed', guard_out = %s, release_proof_file = %s WHERE unique_id = %s"""
        cursor.execute(sql_update, (guard_out, save_name, unique_id))
        
        # Mark items as Borrowed
        cursor.execute("""
            SELECT inventory_id FROM transaction_items ti 
            JOIN transactions t ON ti.transaction_id = t.id 
            WHERE t.unique_id = %s
        """, (unique_id,))
        items = cursor.fetchall()
        for item in items:
            cursor.execute("UPDATE inventory SET status = 'Borrowed' WHERE id = %s", (item[0],))
            
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/return-gatepass', methods=['POST'])
def return_gatepass():
    try:
        # NOTE: Using FormData, so use request.form and request.files
        unique_id = request.form.get('uniqueId')
        serial = request.form.get('serial')
        return_guard = request.form.get('returnGuard')
        return_date = request.form.get('returnDate', datetime.now())
        remarks = request.form.get('remarks')
        
        # Handle File Upload
        file = request.files.get('proofFile')
        if not file:
            return jsonify({"success": False, "message": "Proof of return file is required."})

        filename = secure_filename(file.filename)
        # Create a unique filename to prevent overwrites (e.g., GP-001_original.pdf)
        save_name = f"RET_{unique_id}_{filename}"
        file.save(os.path.join(app.config['UPLOAD_FOLDER'], save_name))

        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        
        # Find Transaction ID
        trans_id = None
        if serial:
            cursor.execute("""
                SELECT t.id FROM transactions t
                JOIN transaction_items ti ON t.id = ti.transaction_id
                JOIN inventory i ON ti.inventory_id = i.id
                WHERE t.unique_id = %s AND i.serial_number = %s
                LIMIT 1
            """, (unique_id, serial))
            row = cursor.fetchone()
            if row: trans_id = row['id']
        
        if not trans_id:
            cursor.execute("SELECT id FROM transactions WHERE unique_id = %s LIMIT 1", (unique_id,))
            row = cursor.fetchone()
            if row: trans_id = row['id']

        if not trans_id:
            return jsonify({"success": False, "message": "Transaction not found."})

        # Update Transaction with File Path
        # IMPORTANT: Run SQL: ALTER TABLE transactions ADD COLUMN return_proof_file VARCHAR(255);
        sql_update = """UPDATE transactions SET actual_return_date = %s, guard_in = %s, return_remarks = %s, status = 'Returned', return_proof_file = %s WHERE id = %s"""
        cursor.execute(sql_update, (return_date, return_guard, remarks, save_name, trans_id))
        
        # Release Items
        cursor.execute("SELECT inventory_id FROM transaction_items WHERE transaction_id = %s", (trans_id,))
        for item in cursor.fetchall():
            cursor.execute("UPDATE inventory SET status = 'Available' WHERE id = %s", (item['inventory_id'],))
            
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/gatepass/extend', methods=['POST'])
def extend_gatepass():
    try:
        data = request.json
        uid = data.get('uniqueId')
        new_date = data.get('newDate')
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Update return_date for all items in this transaction
        cursor.execute("UPDATE transactions SET est_return_date = %s WHERE unique_id = %s", (new_date, uid))
        conn.commit()
        
        log_activity(cursor, data.get('adminEmail'), "Extended Return Date", f"Gate Pass {uid} extended to {new_date}")
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/import-inventory', methods=['POST'])
def import_inventory():
    try:
        if 'file' not in request.files: return jsonify({"success": False, "message": "No file part"})
        file = request.files['file']
        if file.filename == '': return jsonify({"success": False, "message": "No selected file"})
        
        df = pd.read_excel(file).fillna('')
        # Expected columns: serial_number, asset_no, property_number, equipment_type
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        count = 0
        for index, row in df.iterrows():
            # Basic upsert logic
            sql = """INSERT INTO inventory (serial_number, asset_no, property_number, equipment_type, status)
                     VALUES (%s, %s, %s, %s, 'Available')
                     ON DUPLICATE KEY UPDATE asset_no=VALUES(asset_no), property_number=VALUES(property_number)"""
            cursor.execute(sql, (str(row['serial_number']), str(row['asset_no']), str(row['property_number']), str(row['equipment_type'])))
            count += 1

        conn.commit()
        return jsonify({"success": True, "message": f"Imported {count} items."})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

@app.route('/api/inventory/delete', methods=['POST'])
def delete_inventory():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        # Check foreign key constraint first
        cursor.execute("SELECT count(*) FROM transaction_items WHERE inventory_id = %s", (request.json['id'],))
        if cursor.fetchone()[0] > 0:
            return jsonify({"success": False, "message": "Cannot delete: Item in use."})
            
        cursor.execute("DELETE FROM inventory WHERE id = %s", (request.json['id'],))
        conn.commit()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    finally:
        if 'conn' in locals() and conn.is_connected(): conn.close()

if __name__ == '__main__':
    print("Server running on http://127.0.0.1:5000")
    app.run(debug=True, port=5000)