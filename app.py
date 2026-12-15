
from dotenv import load_dotenv
load_dotenv()

import streamlit as st
import os
import sqlite3
from google import genai

# Load Gemini API Key
api_key = os.getenv("GEMINI_API_KEY")

if not api_key:
    st.error("Gemini API key not found. Please check your .env file.")
    st.stop()

client = genai.Client(api_key=api_key.strip())


# Function to generate SQL query using Gemini
def get_gemini_response(question, prompt):
    response = client.models.generate_content(
        model="gemini-3.5-flash",
        contents=[prompt[0], question]
    )
    return response.text.strip()


# Function to retrieve data from SQLite database
def read_sql_query(sql, db):
    conn = sqlite3.connect(db)

    try:
        cur = conn.cursor()

        # Only allow SELECT queries
        sql = sql.strip().replace("```sql", "").replace("```", "").strip()

        if not sql.upper().startswith("SELECT"):
            raise ValueError("Only SELECT queries are allowed.")

        cur.execute(sql)
        rows = cur.fetchall()

        return rows

    finally:
        conn.close()


# Define Prompt
prompt = [
    """
    You are an expert in converting English questions into SQL queries.

    The SQL database name is STUDENT.
    It contains the following columns:
    NAME, CLASS, SECTION.

    Example 1:
    Question: How many student records are present?
    SQL: SELECT COUNT(*) FROM STUDENT;

    Example 2:
    Question: Tell me all students studying in Data Science class.
    SQL: SELECT * FROM STUDENT WHERE CLASS = 'Data Science';

    Return ONLY the SQL query.
    Do not include markdown, code fences, or explanations.
    Generate only SELECT queries.
    """
]


# Streamlit App
st.set_page_config(page_title="Gemini SQL App", page_icon="📊")

st.title("📊 Gemini App To Retrieve SQL Data")
st.write("Ask questions in English and get answers from your SQL database.")

question = st.text_input("Enter your question:")

submit = st.button("Ask the Question")

if submit:

    if not question.strip():
        st.warning("Please enter a question.")

    else:
        try:
            with st.spinner("Generating SQL query..."):

                sql_query = get_gemini_response(question, prompt)

            st.subheader("Generated SQL Query")
            st.code(sql_query, language="sql")

            with st.spinner("Fetching database results..."):

                response = read_sql_query(sql_query, "student.db")

            st.subheader("Database Response")

            if response:
                st.write(response)
            else:
                st.info("No records found.")

        except Exception as e:
            st.error(f"Error: {str(e)}")
