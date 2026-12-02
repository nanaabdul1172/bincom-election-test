import os
from datetime import datetime
import mysql.connector
from flask import Flask, render_template, request, jsonify, redirect, url_for, flash

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "bincom-election-secret-2026")


def get_db():
    ssl_ca = os.getenv("DB_SSL_CA")
    connect_kwargs = {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "port": int(os.getenv("DB_PORT", 3306)),
        "user": os.getenv("DB_USER", "root"),
        "password": os.getenv("DB_PASSWORD", ""),
        "database": os.getenv("DB_NAME", "bincom_test"),
        "ssl_disabled": False,
    }
    if ssl_ca:
        connect_kwargs["ssl_ca"] = ssl_ca
    return mysql.connector.connect(**connect_kwargs)



def get_delta_lgas(cursor):
    cursor.execute(
        "SELECT lga_id, lga_name FROM lga WHERE state_id = 25 ORDER BY lga_name ASC"
    )
    return cursor.fetchall()

@app.route("/_seed-once")
def seed_once():
    conn = get_db()
    cursor = conn.cursor()
    try:
        with open("Bincom_test.sql", "r", encoding="utf-8", errors="ignore") as f:
            sql_text = f.read().replace("0000-00-00 00:00:00", "2011-04-27 00:00:00")

        statements = []
        for stmt in sql_text.split(";\n"):
            cleaned = "\n".join(
                line for line in stmt.splitlines()
                if not line.strip().startswith("--")
                and not line.strip().startswith("/*!")
                and not line.strip().upper().startswith("CREATE DATABASE")
                and not line.strip().upper().startswith("USE ")
            ).strip()
            if cleaned:
                statements.append(cleaned)

        for stmt in statements:
            cursor.execute(stmt)
        conn.commit()

        cursor.execute("SELECT COUNT(*) FROM lga WHERE state_id = 25")
        count = cursor.fetchone()[0]
        return f"Seeded successfully. Delta LGAs in DB: {count}"
    except Exception as e:
        conn.rollback()
        return f"Seed failed: {e}", 500
    finally:
        cursor.close()
        conn.close()



# ---------------- QUESTION 1: Individual Polling Unit Results ----------------
@app.route("/")
@app.route("/question1")
def question1():
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    try:
        lgas = get_delta_lgas(cursor)
    finally:
        cursor.close()
        conn.close()
    return render_template("question1.html", lgas=lgas)


@app.route("/api/wards")
def api_wards():
    lga_id = request.args.get("lga_id", type=int)
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT ward_id, ward_name FROM ward WHERE lga_id = %s ORDER BY ward_name ASC",
            (lga_id,),
        )
        return jsonify(cursor.fetchall())
    finally:
        cursor.close()
        conn.close()


@app.route("/api/polling-units")
def api_polling_units():
    lga_id = request.args.get("lga_id", type=int)
    ward_id = request.args.get("ward_id", type=int)
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT uniqueid, polling_unit_number, polling_unit_name
            FROM polling_unit
            WHERE lga_id = %s AND ward_id = %s
            ORDER BY polling_unit_name ASC
            """,
            (lga_id, ward_id),
        )
        return jsonify(cursor.fetchall())
    finally:
        cursor.close()
        conn.close()


@app.route("/api/pu-results")
def api_pu_results():
    uniqueid = request.args.get("uniqueid", type=int)
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT party_abbreviation, party_score
            FROM announced_pu_results
            WHERE polling_unit_uniqueid = %s
            ORDER BY party_abbreviation ASC
            """,
            (uniqueid,),
        )
        rows = cursor.fetchall()
        total = sum(int(r["party_score"]) for r in rows)
        return jsonify({"results": rows, "total": total})
    finally:
        cursor.close()
        conn.close()


# ---------------- QUESTION 2: Summed LGA Results ----------------
@app.route("/question2")
def question2():
    selected_lga = request.args.get("lga_id", type=int)
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    comparison = []
    lga_name = None
    total_summed = 0
    total_announced = 0

    try:
        lgas = get_delta_lgas(cursor)

        if selected_lga:
            for item in lgas:
                if item["lga_id"] == selected_lga:
                    lga_name = item["lga_name"]
                    break

            # Summed from polling units under the LGA (NOT from announced_lga_results)
            cursor.execute(
                """
                SELECT r.party_abbreviation AS party, SUM(r.party_score) AS summed_score
                FROM announced_pu_results r
                INNER JOIN polling_unit p ON r.polling_unit_uniqueid = p.uniqueid
                WHERE p.lga_id = %s
                GROUP BY r.party_abbreviation
                ORDER BY r.party_abbreviation ASC
                """,
                (selected_lga,),
            )
            summed_rows = {
                row["party"].strip(): int(row["summed_score"])
                for row in cursor.fetchall()
            }

            # Fetch announced_lga_results strictly for comparison
            cursor.execute(
                """
                SELECT party_abbreviation AS party, party_score AS announced_score
                FROM announced_lga_results
                WHERE lga_name = %s
                ORDER BY party_abbreviation ASC
                """,
                (str(selected_lga),),
            )
            announced_rows = {
                row["party"].strip(): int(row["announced_score"])
                for row in cursor.fetchall()
            }

            all_parties = sorted(set(summed_rows.keys()) | set(announced_rows.keys()))
            for party in all_parties:
                s_val = summed_rows.get(party, 0)
                a_val = announced_rows.get(party, 0)
                total_summed += s_val
                total_announced += a_val
                comparison.append(
                    {
                        "party": party,
                        "summed": s_val,
                        "announced": a_val,
                        "diff": s_val - a_val,
                    }
                )
    finally:
        cursor.close()
        conn.close()

    return render_template(
        "question2.html",
        lgas=lgas,
        selected_lga=selected_lga,
        lga_name=lga_name,
        comparison=comparison,
        total_summed=total_summed,
        total_announced=total_announced,
    )


# ---------------- QUESTION 3: Store Results for New Polling Unit ----------------
PARTIES = ["PDP", "DPP", "ACN", "PPA", "CDC", "JP", "ANPP", "LABOUR", "CPP"]


@app.route("/question3", methods=["GET", "POST"])
def question3():
    conn = None
    cursor = None
    lgas = []
    wards = []
    message = None
    error = None

    try:
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        lgas = get_delta_lgas(cursor)

        cursor.execute(
            """
            SELECT ward_id, ward_name, lga_id
            FROM ward
            ORDER BY ward_name ASC
            """
        )
        wards = cursor.fetchall()

        if request.method == "POST":
            lga_id = request.form.get("lga_id", type=int)
            ward_id = request.form.get("ward_id", type=int)
            polling_unit_name = (request.form.get("polling_unit_name") or "").strip()
            polling_unit_number = (request.form.get("polling_unit_number") or "").strip()
            entered_by_user = (request.form.get("entered_by_user") or "admin").strip()
            user_ip = request.remote_addr or "127.0.0.1"

            if not lga_id or not ward_id or not polling_unit_name:
                error = "Please select an LGA, a ward, and enter a polling unit name."
            else:
                cursor.execute("SELECT COALESCE(MAX(uniqueid), 0) + 1 AS next_id FROM polling_unit")
                next_pu_id = int(cursor.fetchone()["next_id"])

                cursor.execute(
                    """
                    INSERT INTO polling_unit (
                        uniqueid,
                        polling_unit_id,
                        ward_id,
                        lga_id,
                        polling_unit_number,
                        polling_unit_name,
                        entered_by_user,
                        date_entered,
                        user_ip_address
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, NOW(), %s)
                    """,
                    (
                        next_pu_id,
                        str(next_pu_id),
                        ward_id,
                        lga_id,
                        polling_unit_number or str(next_pu_id),
                        polling_unit_name,
                        entered_by_user or "admin",
                        user_ip,
                    ),
                )

                inserted_scores = 0
                for party in PARTIES:
                    raw_score = (request.form.get(f"score_{party}") or "").strip()
                    if raw_score != "":
                        score = int(raw_score)
                        cursor.execute(
                            """
                            INSERT INTO announced_pu_results (
                                polling_unit_uniqueid,
                                party_abbreviation,
                                party_score,
                                entered_by_user,
                                date_entered,
                                user_ip_address
                            )
                            VALUES (%s, %s, %s, %s, NOW(), %s)
                            """,
                            (
                                str(next_pu_id),
                                party,
                                score,
                                entered_by_user or "admin",
                                user_ip,
                            ),
                        )
                        inserted_scores += 1

                conn.commit()
                message = (
                    f"Saved new polling unit '{polling_unit_name}' (ID: {next_pu_id}) "
                    f"with {inserted_scores} party score(s)."
                )
    except Exception as exc:
        if conn:
            conn.rollback()
        error = f"Could not process Question 3: {exc}"
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()

    return render_template(
        "question3.html",
        lgas=lgas,
        wards=wards,
        parties=PARTIES,
        message=message,
        error=error,
    )
