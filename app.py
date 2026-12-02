import os
from datetime import datetime
import mysql.connector
from flask import Flask, render_template, request, jsonify, redirect, url_for, flash

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "bincom-election-secret-2026")


def get_db():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", 3306)),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "bincom_test"),
    )


def get_delta_lgas(cursor):
    cursor.execute(
        "SELECT lga_id, lga_name FROM lga WHERE state_id = 25 ORDER BY lga_name ASC"
    )
    return cursor.fetchall()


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
@app.route("/question3", methods=["GET", "POST"])
def question3():
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    try:
        lgas = get_delta_lgas(cursor)

        # Fetch all parties dynamically from the party table (fallback to distinct parties)
        cursor.execute("SELECT partyname FROM party ORDER BY partyname ASC")
        party_rows = cursor.fetchall()
        if party_rows:
            parties = [p["partyname"].strip() for p in party_rows]
        else:
            cursor.execute(
                "SELECT DISTINCT party_abbreviation FROM announced_pu_results ORDER BY party_abbreviation ASC"
            )
            parties = [p["party_abbreviation"].strip() for p in cursor.fetchall()]

        if request.method == "POST":
            lga_id = request.form.get("lga_id", type=int)
            ward_id = request.form.get("ward_id", type=int)
            pu_number = request.form.get("polling_unit_number", "").strip()
            pu_name = request.form.get("polling_unit_name", "").strip()
            pu_desc = request.form.get("polling_unit_description", "").strip()
            entered_by = request.form.get("entered_by_user", "Admin").strip() or "Admin"

            if not (lga_id and ward_id and pu_number and pu_name):
                flash("Please select an LGA, Ward, and provide Polling Unit Number and Name.", "error")
                return redirect(url_for("question3"))

            # Get uniquewardid from ward table if available
            cursor.execute(
                "SELECT uniqueid FROM ward WHERE ward_id = %s AND lga_id = %s LIMIT 1",
                (ward_id, lga_id),
            )
            ward_rec = cursor.fetchone()
            uniquewardid = ward_rec["uniqueid"] if ward_rec else None

            # Generate next polling_unit_id within the ward
            cursor.execute(
                "SELECT COALESCE(MAX(polling_unit_id), 0) + 1 AS next_id FROM polling_unit WHERE ward_id = %s",
                (ward_id,),
            )
            next_pu_id = cursor.fetchone()["next_id"]

            # 1. Insert new polling unit into polling_unit table
            cursor.execute(
                """
                INSERT INTO polling_unit
                (polling_unit_id, ward_id, lga_id, uniquewardid, polling_unit_number, polling_unit_name, polling_unit_description, entered_by_user, date_entered, user_ip_address)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    next_pu_id,
                    ward_id,
                    lga_id,
                    uniquewardid,
                    pu_number,
                    pu_name,
                    pu_desc,
                    entered_by,
                    datetime.now(),
                    request.remote_addr or "127.0.0.1",
                ),
            )
            new_uniqueid = cursor.lastrowid

            # 2. Insert scores for ALL parties into announced_pu_results
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ip_addr = request.remote_addr or "127.0.0.1"

            for party in parties:
                score_raw = request.form.get(f"score_{party}", "0").strip()
                score = int(score_raw) if score_raw.isdigit() else 0
                cursor.execute(
                    """
                    INSERT INTO announced_pu_results
                    (polling_unit_uniqueid, party_abbreviation, party_score, entered_by_user, date_entered, user_ip_address)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (str(new_uniqueid), party[:4], score, entered_by, now_str, ip_addr),
                )

            conn.commit()
            flash(
                f"Saved '{pu_name}' (Unique ID: {new_uniqueid}) with results for all {len(parties)} parties!",
                "success",
            )
            return redirect(url_for("question3"))
    finally:
        cursor.close()
        conn.close()

    return render_template("question3.html", lgas=lgas, parties=parties)


if __name__ == "__main__":
    app.run(debug=True)