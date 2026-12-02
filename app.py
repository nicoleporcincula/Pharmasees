
import asyncio
import threading
from datetime import datetime
from pathlib import Path
from flask import Flask, jsonify, request, send_from_directory
from bleak import BleakScanner, BleakClient
from database import get_connection, init_db, seed_initial_data

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

TARGET_NAME = "PharmaSees_ESP32"
CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"

app = Flask(__name__, static_folder=str(FRONTEND_DIR), static_url_path="")

db_lock = threading.Lock()
ble_lock = threading.Lock()

# Automatic inventory tracking
inventory_lock = threading.Lock()
last_inventory_report = {1: None, 2: None, 3: None}

init_db()
seed_initial_data()

# ========================================
# SHARED BLE CONNECTION MANAGER
# ========================================

ble_loop = None
ble_client = None
ble_thread = None
ble_ready = threading.Event()

# ========================================
# AUTHORIZED LOAD-CELL STOCK-IN HANDLER
# ========================================

def ble_notification_handler(sender, data):
    try:
        message = data.decode("utf-8").strip()
        print(f"BLE NOTIFICATION: {message}")

        if not message.startswith("WEIGHT:"):
            print(f"Ignored BLE message: {message}")
            return

        parts = message.split(":")
        if len(parts) != 4:
            print("Invalid WEIGHT notification.")
            return

        _, platform, weight, detected_count = parts

        platform = int(platform)
        weight = float(weight)
        detected_count = int(detected_count)

        if platform not in (1, 2, 3) or detected_count < 0:
            print("Invalid platform or detected count.")
            return

        # PLATFORM TO MEDICINE
        platform_medicine_map = {
            1: "MED-001",
            2: "MED-002",
            3: "MED-003"
        }

        med_code = platform_medicine_map[platform]

        with db_lock:
            conn = get_connection()

            try:
                conn.execute("BEGIN IMMEDIATE")

                # GET PREVIOUS READING
                previous = conn.execute(
                    """
                    SELECT weight, detected_count
                    FROM platform_readings
                    WHERE platform_id = ?
                    """,
                    (platform,)
                ).fetchone()

                if previous is None:
                    previous_count = 0
                    previous_weight = 0.0
                else:
                    previous_count = previous["detected_count"]
                    previous_weight = previous["weight"]

                quantity_change = detected_count - previous_count

                # IGNORE DUPLICATE COUNT NOTIFICATIONS
                if quantity_change == 0:
                    conn.execute(
                        """
                        UPDATE platform_readings
                        SET weight = ?,
                            updated_at = datetime('now', 'localtime')
                        WHERE platform_id = ?
                        """,
                        (weight, platform)
                    )

                    conn.commit()
                    return

                # GET MEDICINE
                med = conn.execute(
                    """
                    SELECT *
                    FROM medicines
                    WHERE med_code = ?
                    """,
                    (med_code,)
                ).fetchone()

                if med is None:
                    raise ValueError(
                        f"Medicine {med_code} not found."
                    )

                # DETERMINE STOCK STATUS
                if detected_count == 0:
                    status = "Out of Stock"
                elif detected_count <= 10:
                    status = "Low Stock"
                else:
                    status = "Available"

                # ==================================
                # WEIGHT INCREASE: STOCK-IN
                # ==================================

                if quantity_change > 0:

                    print(
                        f"STOCK-IN DETECTED | PLATFORM {platform} | "
                        f"+{quantity_change}"
                    )

                # ==================================
                # WEIGHT DECREASE: REMOVAL
                # ==================================

                elif quantity_change < 0:

                    removed_quantity = abs(quantity_change)

                    print(
                        f"REMOVAL DETECTED | PLATFORM {platform} | "
                        f"-{removed_quantity}"
                    )

                    # FIND EXACT MATCHING ACTIVE RETRIEVAL
                    retrieval = conn.execute(
                        """
                        SELECT *
                        FROM retrievals
                        WHERE med_code = ?
                          AND quantity = ?
                          AND status = 'Waiting for Verification'
                          AND sensor_verified = 0
                          AND pos_verified = 0
                        ORDER BY id DESC
                        LIMIT 1
                        """,
                        (med_code, removed_quantity)
                    ).fetchone()

                    if retrieval:

                        now_str = datetime.now().strftime(
                            "%Y-%m-%d %H:%M:%S"
                        )

                        # APPROVE LOAD-CELL VERIFICATION
                        conn.execute(
                            """
                            UPDATE retrievals
                            SET sensor_verified = 1,
                                queue_state = 'Awaiting POS',
                                weight_before = ?,
                                weight_after = ?,
                                verification_message = ?,
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                previous_weight,
                                weight,
                                "Load-cell verification passed. "
                                "Awaiting POS barcode verification.",
                                now_str,
                                retrieval["id"]
                            )
                        )

                        print(
                            "AUTHORIZED REMOVAL | "
                            f"Retrieval ID: {retrieval['id']} | "
                            "Awaiting POS verification."
                        )

                    else:

                        print(
                            "UNAUTHORIZED REMOVAL DETECTED | "
                            f"PLATFORM {platform} | "
                            f"Medicine: {med_code} | "
                            f"Removed: {removed_quantity}"
                        )

                        # ==================================
                        # SAVE SECURITY TRANSACTION
                        # ==================================

                        incident_time = datetime.now()

                        trx_number = (
                            f"TRX-SEC-"
                            f"{incident_time.strftime('%Y%m%d%H%M%S%f')}"
                            f"-P{platform}"
                        )

                        formatted_time = incident_time.strftime(
                            "%b %d, %Y • %I:%M %p"
                        )

                        conn.execute(
                            """
                            INSERT INTO transactions (
                                trx_number,
                                med_code,
                                medicine_name,
                                brand,
                                counter_id,
                                platform_id,
                                quantity,
                                created_at,
                                result
                            )
                            VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)
                            """,
                            (
                                trx_number,
                                med["med_code"],
                                med["name"],
                                med["brand"],
                                platform,
                                removed_quantity,
                                formatted_time,
                                "Unauthorized Removal"
                            )
                        )

                        print(
                            "SECURITY INCIDENT SAVED | "
                            f"{trx_number} | "
                            f"Platform {platform} | "
                            f"Removed: {removed_quantity}"
                        )

                # ==================================
                # UPDATE PLATFORM READING
                # ==================================

                conn.execute(
                    """
                    INSERT INTO platform_readings (
                        platform_id,
                        weight,
                        detected_count,
                        updated_at
                    )
                    VALUES (?, ?, ?, datetime('now', 'localtime'))
                    ON CONFLICT(platform_id)
                    DO UPDATE SET
                        weight = excluded.weight,
                        detected_count = excluded.detected_count,
                        updated_at = excluded.updated_at
                    """,
                    (platform, weight, detected_count)
                )

                # ==================================
                # UPDATE ACTUAL MEDICINE STOCK
                # ==================================

                conn.execute(
                    """
                    UPDATE medicines
                    SET stock = ?,
                        status = ?
                    WHERE med_code = ?
                    """,
                    (detected_count, status, med_code)
                )

                conn.commit()

                print(
                    f"PLATFORM {platform} UPDATED | "
                    f"Weight: {weight:.2f} g | "
                    f"Count: {detected_count}"
                )

                print(
                    f"MEDICINE STOCK UPDATED | "
                    f"{med_code} | "
                    f"Stock: {detected_count} | "
                    f"Status: {status}"
                )

            except Exception as e:
                conn.rollback()
                print(f"WEIGHT DATABASE ERROR: {e}")

            finally:
                conn.close()

    except Exception as e:
        print(f"BLE NOTIFICATION ERROR: {e}")

async def ble_connection_worker():
    global ble_client

    while True:

        try:

            print(f"Searching for {TARGET_NAME}...")

            device = await BleakScanner.find_device_by_name(
                TARGET_NAME,
                timeout=10.0
            )

            if not device:
                print("ESP32 not found. Retrying in 5 seconds...")
                await asyncio.sleep(5)
                continue

            print("ESP32 FOUND. CONNECTING...")

            client = BleakClient(device, timeout=15.0)

            await client.connect()

            if not client.is_connected:
                raise ConnectionError("BLE connection failed.")

            ble_client = client

            print("BLE CONNECTED.")

            await client.start_notify(
                CHARACTERISTIC_UUID,
                ble_notification_handler
            )

            print("BLE NOTIFICATIONS ENABLED.")
            print("PHARMASEES BLE LISTENER READY.")

            ble_ready.set()

            while client.is_connected:

                await asyncio.sleep(1)

            print("BLE DISCONNECTED.")

            ble_ready.clear()
            ble_client = None

        except Exception as e:

            print(f"BLE CONNECTION ERROR: {e}")

            ble_ready.clear()
            ble_client = None

        await asyncio.sleep(5)


def ble_thread_worker():

    global ble_loop

    ble_loop = asyncio.new_event_loop()

    asyncio.set_event_loop(ble_loop)

    ble_loop.run_until_complete(
        ble_connection_worker()
    )


def start_ble_listener():

    global ble_thread

    if ble_thread and ble_thread.is_alive():
        return

    ble_thread = threading.Thread(
        target=ble_thread_worker,
        daemon=True
    )

    ble_thread.start()


async def send_ble_command_async(command):

    if ble_client is None or not ble_client.is_connected:

        raise ConnectionError(
            "ESP32 is not connected to the BLE listener."
        )

    await ble_client.write_gatt_char(
        CHARACTERISTIC_UUID,
        command.encode("utf-8"),
        response=True
    )


def send_ble_command(command):

    if not ble_ready.wait(timeout=15):

        raise ConnectionError(
            "ESP32 BLE listener is not ready."
        )

    if ble_loop is None:

        raise ConnectionError(
            "BLE event loop is not running."
        )

    with ble_lock:

        future = asyncio.run_coroutine_threadsafe(
            send_ble_command_async(command),
            ble_loop
        )

        future.result(timeout=15)


def create_transaction(conn, retrieval, med, result):
    now = datetime.now()
    trx_number = f"TRX-{now.strftime('%Y%m%d')}-{retrieval['id']:03d}"
    formatted_time = now.strftime("%b %d, %Y • %I:%M %p")

    conn.execute(
        """
        INSERT INTO transactions
        (trx_number, med_code, medicine_name, brand, counter_id,
         quantity, created_at, result)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            trx_number,
            med["med_code"],
            med["name"],
            med["brand"],
            retrieval["counter_id"],
            retrieval["quantity"],
            formatted_time,
            result
        )
    )

    return trx_number



def finalize_retrieval(retrieval_id, result="Verified"):
    conn = get_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        retrieval = conn.execute(
            "SELECT * FROM retrievals WHERE id = ?",
            (retrieval_id,)
        ).fetchone()

        if not retrieval:
            conn.rollback()
            return None

        if retrieval["status"] != "Waiting for Verification":
            conn.rollback()
            return None

        if not retrieval["sensor_verified"] or not retrieval["pos_verified"]:
            conn.rollback()
            return None

        med = conn.execute(
            "SELECT * FROM medicines WHERE med_code = ?",
            (retrieval["med_code"],)
        ).fetchone()

        if not med:
            conn.rollback()
            return None

        # Inventory is updated by automatic load-cell reports.
        # Do NOT subtract stock here again.

        trx_number = create_transaction(
            conn,
            retrieval,
            med,
            result
        )

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        conn.execute(
            """
            UPDATE retrievals
            SET status = ?,
                queue_state = 'Completed',
                completed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (result, now_str, now_str, retrieval_id)
        )

        conn.commit()
        return trx_number

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()



@app.route("/")
def serve_dashboard():
    return send_from_directory(FRONTEND_DIR, "dashboard.html")


@app.route("/<path:filename>")
def serve_frontend_files(filename):
    return send_from_directory(FRONTEND_DIR, filename)


@app.route("/api/platform-readings", methods=["GET"])
def get_platform_readings():
    conn = get_connection()

    try:
        rows = conn.execute(
            """
            SELECT platform_id, weight, detected_count, updated_at
            FROM platform_readings
            ORDER BY platform_id ASC
            """
        ).fetchall()

        return jsonify([dict(row) for row in rows])

    finally:
        conn.close()


@app.route("/api/medicines", methods=["GET"])
def get_medicines():
    conn = get_connection()

    try:
        rows = conn.execute(
            "SELECT * FROM medicines ORDER BY compartment ASC"
        ).fetchall()

        return jsonify([dict(row) for row in rows])

    finally:
        conn.close()


@app.route("/api/medicines/<med_code>/restock", methods=["POST"])
def restock_medicine(med_code):
    return jsonify({
        "error": "Direct restocking is disabled. Stock-in must be verified by the load-cell system."
    }), 410


@app.route("/api/medicines/<med_code>/barcode", methods=["PUT"])
def update_medicine_barcode(med_code):
    data = request.get_json() or {}
    barcode = (data.get("barcode") or "").strip()

    if not barcode:
        return jsonify({"error": "Barcode cannot be empty."}), 400

    conn = get_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        med = conn.execute(
            "SELECT med_code FROM medicines WHERE med_code = ?",
            (med_code,)
        ).fetchone()

        if not med:
            conn.rollback()
            return jsonify({"error": "Medicine not found."}), 404

        dup = conn.execute(
            "SELECT med_code FROM medicines WHERE barcode = ? AND med_code != ?",
            (barcode, med_code)
        ).fetchone()

        if dup:
            conn.rollback()
            return jsonify({
                "error": f"Barcode already assigned to {dup['med_code']}."
            }), 409

        conn.execute(
            "UPDATE medicines SET barcode = ? WHERE med_code = ?",
            (barcode, med_code)
        )

        conn.commit()

        return jsonify({
            "med_code": med_code,
            "barcode": barcode
        })

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


@app.route("/api/medicines/barcode/<barcode>", methods=["GET"])
def get_medicine_by_barcode(barcode):
    conn = get_connection()

    try:
        med = conn.execute(
            "SELECT * FROM medicines WHERE barcode = ?",
            (barcode.strip(),)
        ).fetchone()

        if not med:
            return jsonify({
                "error": f"Barcode '{barcode}' is not registered."
            }), 404

        return jsonify(dict(med))

    finally:
        conn.close()


@app.route("/api/restocks", methods=["GET"])
def get_restock_logs():
    conn = get_connection()

    try:
        rows = conn.execute(
            "SELECT * FROM restock_logs ORDER BY id DESC"
        ).fetchall()

        return jsonify([dict(row) for row in rows])

    finally:
        conn.close()


@app.route("/api/transactions", methods=["GET"])
def get_transactions():
    counter_id = request.args.get("counter_id")

    conn = get_connection()

    try:
        if counter_id is not None:
            try:
                counter_id = int(counter_id)
            except ValueError:
                return jsonify({"error": "Invalid counter ID."}), 400

            if counter_id not in (1, 2, 3):
                return jsonify({"error": "Invalid counter ID."}), 400

            rows = conn.execute(
                """
                SELECT * FROM transactions
                WHERE counter_id = ?
                   OR result = 'Unauthorized Removal'
                ORDER BY id DESC
                """,
                (counter_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM transactions ORDER BY id DESC"
            ).fetchall()

        return jsonify([dict(row) for row in rows])

    finally:
        conn.close()


@app.route("/api/retrievals", methods=["POST"])
def create_retrieval():
    data = request.get_json() or {}
    med_code = data.get("med_code")

    try:
        counter_id = int(data.get("counter_id", 1))
        quantity = int(data.get("quantity", 1))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid counter or quantity."}), 400

    if counter_id not in (1, 2, 3):
        return jsonify({"error": "Invalid counter selected."}), 400

    if quantity <= 0:
        return jsonify({"error": "Quantity must be greater than 0."}), 400

    conn = get_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        med = conn.execute(
            "SELECT * FROM medicines WHERE med_code = ?",
            (med_code,)
        ).fetchone()

        if not med:
            conn.rollback()
            return jsonify({"error": "Medicine not found."}), 404

        pending_qty = conn.execute(
            """
            SELECT COALESCE(SUM(quantity), 0)
            FROM retrievals
            WHERE med_code = ?
              AND status = 'Waiting for Verification'
            """,
            (med["med_code"],)
        ).fetchone()[0]

        available_stock = med["stock"] - pending_qty

        if available_stock < quantity:
            conn.rollback()
            return jsonify({
                "error": (
                    f"Insufficient available stock for {med['name']}. "
                    f"Available for new requests: {available_stock}"
                )
            }), 400

        cursor = conn.execute(
            """
            INSERT INTO retrievals
            (med_code, compartment, counter_id, quantity, status, queue_state)
            VALUES (?, ?, ?, ?, 'Waiting for Verification', 'Queued')
            """,
            (med["med_code"], med["compartment"], counter_id, quantity)
        )

        retrieval_id = cursor.lastrowid
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

    command = f"REQUEST:{med['compartment']}:{counter_id}"

    try:
        send_ble_command(command)

    except Exception as e:
        conn = get_connection()

        try:
            conn.execute("BEGIN IMMEDIATE")

            conn.execute(
                """
                DELETE FROM retrievals
                WHERE id = ?
                  AND status = 'Waiting for Verification'
                  AND pos_verified = 0
                """,
                (retrieval_id,)
            )

            conn.commit()

        except Exception:
            conn.rollback()
            raise

        finally:
            conn.close()

        return jsonify({
            "error": (
                "Unable to activate compartment LED. "
                f"ESP32 connection failed: {str(e)}"
            )
        }), 503

    return jsonify({
        "retrieval_id": retrieval_id,
        "med_code": med["med_code"],
        "medicine_name": med["name"],
        "compartment": med["compartment"],
        "counter_id": counter_id,
        "quantity": quantity,
        "status": "Waiting for Verification",
        "queue_state": "Queued",
        "led_command": command
    }), 201


@app.route("/api/retrievals/active", methods=["GET"])
def get_active_retrievals():
    counter_id = request.args.get("counter_id")

    conn = get_connection()

    try:
        if counter_id is not None:
            try:
                counter_id = int(counter_id)
            except ValueError:
                return jsonify({"error": "Invalid counter ID."}), 400

            if counter_id not in (1, 2, 3):
                return jsonify({"error": "Invalid counter ID."}), 400

            rows = conn.execute(
                """
                SELECT r.*, m.name AS medicine_name, m.brand,
                       m.barcode, m.image_file
                FROM retrievals r
                JOIN medicines m ON r.med_code = m.med_code
                WHERE r.status = 'Waiting for Verification'
                AND r.sensor_verified = 1
                  AND r.counter_id = ?
                ORDER BY r.id ASC
                """,
                (counter_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT r.*, m.name AS medicine_name, m.brand,
                       m.barcode, m.image_file
                FROM retrievals r
                JOIN medicines m ON r.med_code = m.med_code
                WHERE r.status = 'Waiting for Verification'
                 AND r.sensor_verified = 1
                ORDER BY r.id ASC
                """
            ).fetchall()

        return jsonify([dict(row) for row in rows])

    finally:
        conn.close()


@app.route("/api/retrievals/<int:retrieval_id>", methods=["GET"])
def get_retrieval_status(retrieval_id):
    conn = get_connection()

    try:
        retrieval = conn.execute(
            """
            SELECT r.*, m.name AS medicine_name
            FROM retrievals r
            JOIN medicines m ON r.med_code = m.med_code
            WHERE r.id = ?
            """,
            (retrieval_id,)
        ).fetchone()

        if not retrieval:
            return jsonify({"error": "Retrieval not found"}), 404

        return jsonify(dict(retrieval))

    finally:
        conn.close()


@app.route("/api/retrievals/<int:retrieval_id>/pos-verify", methods=["POST"])
def verify_pos_barcode(retrieval_id):
    data = request.get_json() or {}
    scanned_med_code = (data.get("med_code") or "").strip().upper()

    try:
        scanned_qty = int(data.get("quantity", 0))
    except (ValueError, TypeError):
        return jsonify({
            "verified": False,
            "error": "Invalid scanned quantity."
        }), 400

    conn = get_connection()

    try:
        conn.execute("BEGIN IMMEDIATE")

        retrieval = conn.execute(
            """
            SELECT r.*, m.name AS medicine_name
            FROM retrievals r
            JOIN medicines m ON r.med_code = m.med_code
            WHERE r.id = ?
            """,
            (retrieval_id,)
        ).fetchone()

        if not retrieval:
            conn.rollback()
            return jsonify({
                "verified": False,
                "error": "Active retrieval request not found."
            }), 404

        if retrieval["status"] != "Waiting for Verification":
            conn.rollback()
            return jsonify({
                "verified": False,
                "error": "This retrieval has already been processed."
            }), 409

        if retrieval["pos_verified"]:
            conn.rollback()
            return jsonify({
                "verified": False,
                "error": "POS verification has already passed."
            }), 409

        if not retrieval["sensor_verified"]:
            conn.rollback()
            return jsonify({
                "verified": False,
                "error": "Load-cell verification must pass before POS verification."
            }), 409

        if scanned_med_code != retrieval["med_code"]:
            conn.rollback()
            return jsonify({
                "verified": False,
                "error": (
                    f"Wrong medicine scanned! Expected "
                    f"{retrieval['medicine_name']} "
                    f"({retrieval['med_code']})."
                )
            }), 400

        if scanned_qty != retrieval["quantity"]:
            conn.rollback()
            return jsonify({
                "verified": False,
                "error": (
                    f"Quantity mismatch! Requested "
                    f"{retrieval['quantity']} pc(s), "
                    f"scanned {scanned_qty} pc(s)."
                )
            }), 400

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        conn.execute(
            """
            UPDATE retrievals
            SET pos_verified = 1,
                queue_state = 'POS Verified',
                started_at = COALESCE(started_at, ?),
                updated_at = ?,
                verification_message = 'POS verification passed.'
            WHERE id = ?
            """,
            (now_str, now_str, retrieval_id)
        )

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

    trx_number = finalize_retrieval(
        retrieval_id,
        result="Verified"
    )

    if not trx_number:
        return jsonify({
            "verified": False,
            "error": (
                "POS verification passed, but "
                "the transaction could not be finalized."
            )
        }), 409

    conn = get_connection()

    try:
        retrieval = conn.execute(
            "SELECT compartment, counter_id FROM retrievals WHERE id = ?",
            (retrieval_id,)
        ).fetchone()

    finally:
        conn.close()

    try:
        send_ble_command(
            f"OFF:{retrieval['compartment']}:{retrieval['counter_id']}"
        )
    except Exception as e:
        print(f"LED shutdown warning: {e}")

    return jsonify({
        "verified": True,
        "pos_verified": True,
        "sensor_verified": True,
        "trx_number": trx_number,
        "message": "Both verifications passed. Transaction completed."
    })


if __name__ == "__main__":
    start_ble_listener()

    app.run(
        debug=True,
        use_reloader=False,
        host="0.0.0.0",
        port=5000,
        ssl_context="adhoc"
    )