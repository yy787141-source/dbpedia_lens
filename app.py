# ============================================================
# app.py - التطبيق الرئيسي لمشروع DBpedia Literature Lens
# Backend: Flask + SPARQLWrapper
# ============================================================

from flask import Flask, render_template, request, session, redirect, url_for
from SPARQLWrapper import SPARQLWrapper, JSON
from datetime import date as dt
import requests as http_requests

# --- إنشاء تطبيق Flask وتعيين مفتاح الجلسة ---
app = Flask(__name__)
app.secret_key = "enset_skikda_2026"

# ⚠️ ضع هنا رابط n8n الخاص بك
N8N_WEBHOOK_URL = "https://n8n.panel.enset-skikda.dz/webhook/a097107d-7646-46ba-acd6-c89eb9722bd4"


def get_endpoint():
    """تحديد نقطة الاستعلام: محلي (GraphDB) أو عبر الإنترنت (DBpedia)"""
    source = session.get('source', 'online')
    if source == "local":
        return "http://localhost:7200/repositories/dbpedia-lit"
    return "https://dbpedia.org/sparql"


def run_query(query, force_online=False):
    """تنفيذ استعلام SPARQL وإعادة النتائج بصيغة JSON"""
    endpoint = "https://dbpedia.org/sparql" if force_online else get_endpoint()
    sparql = SPARQLWrapper(endpoint)
    sparql.setQuery(query)
    sparql.setReturnFormat(JSON)
    try:
        return sparql.query().convert()
    except Exception as e:
        return {"error": str(e), "results": {"bindings": []}, "head": {"vars": []}}


# --- مسار تبديل المصدر بين محلي وإنترنت ---
@app.route("/toggle_source")
def toggle_source():
    current = session.get('source', 'online')
    session['source'] = 'local' if current == 'online' else 'online'
    return redirect(request.referrer or url_for('home'))


# --- الصفحة الرئيسية ---
@app.route("/")
def home():
    return render_template("index.html")


# ============================================================
# الاستعلام الأول Q1: "The Tome Raider"
# الهدف: عرض الكتب التي تتجاوز 500 صفحة مرتبةً تنازلياً
# ============================================================
@app.route("/q1")
def q1():
    query = """
    PREFIX dbo: <http://dbpedia.org/ontology/>
    PREFIX dbp: <http://dbpedia.org/property/>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>

    SELECT DISTINCT ?Book_Title ?Pages ?Author_Name WHERE {

      ?book a dbo:Book .

      { ?book dbo:numberOfPages ?p_val . }
      UNION
      { ?book dbp:pages ?p_val . }

      OPTIONAL {
        { ?book dbo:author ?author . }
        UNION
        { ?book dbp:author ?author . }
      }

      OPTIONAL { ?book rdfs:label ?bLabel . FILTER(lang(?bLabel) = "en") }
      OPTIONAL { ?author rdfs:label ?aLabel . FILTER(lang(?aLabel) = "en") }

      BIND(xsd:integer(?p_val) AS ?Pages)
      BIND(COALESCE(?bLabel, REPLACE(REPLACE(STR(?book), "^.*[/#]", ""), "_", " ")) AS ?Book_Title)
      BIND(COALESCE(?aLabel, REPLACE(REPLACE(STR(?author), "^.*[/#]", ""), "_", " "), "Not Available") AS ?Author_Name)

      FILTER(?Pages > 500 && ?Pages < 3000)
    }
    ORDER BY DESC(?Pages)
    LIMIT 20
    """
    results = run_query(query)
    return render_template("table.html", results=results, title="Q1: Large Books Catalog (>500 Pages)")


# ============================================================
# الاستعلام الثاني Q2: "The Prolific Writer"
# الهدف: عرض المؤلفين الذين كتبوا أكثر من كتابين
# ============================================================
@app.route("/q2")
def q2():
    query = """
    PREFIX dbo: <http://dbpedia.org/ontology/>
    PREFIX dbp: <http://dbpedia.org/property/>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

    SELECT ?Author_Name (COUNT(?book) AS ?Books_Count) WHERE {

      { ?book dbo:author ?author . }
      UNION
      { ?book dbp:author ?author . }

      OPTIONAL { ?author rdfs:label ?label . FILTER(lang(?label) = "en") }

      BIND(COALESCE(?label, REPLACE(REPLACE(STR(?author), "^.*[/#]", ""), "_", " ")) AS ?Author_Name)

      FILTER(STRLEN(STR(?Author_Name)) > 3)
      FILTER(!CONTAINS(LCASE(STR(?Author_Name)), "yes"))
      FILTER(!CONTAINS(LCASE(STR(?Author_Name)), "no"))
    }
    GROUP BY ?Author_Name
    HAVING (COUNT(?book) > 2)
    ORDER BY DESC(?Books_Count)
    LIMIT 20
    """
    results = run_query(query)
    return render_template("table.html", results=results, title="Q2: Most Prolific Writers")


# ============================================================
# الاستعلام الثالث Q3: "The Birthday Curator"
# الهدف: عرض الكتّاب المولودين في يوم محدد
# ============================================================
@app.route("/q3")
def q3():
    user_date = request.args.get("date")
    target_date = user_date if user_date else dt.today().strftime("%m-%d")

    query = f"""
    PREFIX dbo: <http://dbpedia.org/ontology/>
    PREFIX foaf: <http://xmlns.com/foaf/0.1/>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

    SELECT DISTINCT ?name ?abstract ?image WHERE {{

      ?author a dbo:Writer .
      ?author dbo:birthDate ?birth .

      FILTER (CONTAINS(STR(?birth), "{target_date}"))

      ?author rdfs:label ?name .
      FILTER (lang(?name) = "en")

      OPTIONAL {{ ?author dbo:abstract ?abstract . FILTER (lang(?abstract) = "en") }}

      OPTIONAL {{
        ?author dbo:thumbnail ?img .
        BIND(STR(REPLACE(STR(?img), "http://", "https://")) AS ?image)
      }}
    }}
    LIMIT 20
    """

    results = run_query(query, force_online=True)
    return render_template("card.html", results=results, title=f"Authors Born on {target_date}")


# ============================================================
# الاستعلام الرابع Q4: "AI Natural Language Search"
# الهدف: تحويل سؤال بالإنجليزية إلى SPARQL عبر n8n + Gemini
# ============================================================
@app.route("/search", methods=["GET", "POST"])
def search():
    results = None
    question = ""
    generated_query = ""
    error = None

    if request.method == "POST":
        question = request.form.get("question", "").strip()
        if question:
            try:
                # 1. إرسال السؤال لـ n8n ليولد استعلام SPARQL
                n8n_response = http_requests.post(
                    N8N_WEBHOOK_URL,
                    json={"question": question},
                    timeout=30
                )
                n8n_data = n8n_response.json()

                # 2. استخراج الاستعلام من رد n8n
                generated_query = ""
                if isinstance(n8n_data, list):
                    generated_query = n8n_data[0].get("output", "")
                elif isinstance(n8n_data, dict):
                    generated_query = n8n_data.get("output", n8n_data.get("text", ""))

                # 3. تنظيف الاستعلام من markdown إن وُجد
                generated_query = generated_query.strip()
                if generated_query.startswith("```"):
                    lines = generated_query.split("\n")
                    generated_query = "\n".join(
                        l for l in lines if not l.startswith("```")
                    ).strip()

                # 4. تنفيذ الاستعلام على DBpedia
                if generated_query:
                    results = run_query(generated_query, force_online=True)
                else:
                    error = "n8n did not return a valid SPARQL query."

            except Exception as e:
                error = f"Error contacting n8n: {str(e)}"

    return render_template(
        "search.html",
        question=question,
        generated_query=generated_query,
        results=results,
        error=error,
        title="AI Natural Language Search"
    )


# --- نقطة تشغيل التطبيق ---
if __name__ == "__main__":
    app.run(debug=True)
