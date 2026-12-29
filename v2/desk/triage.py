"""Explainable bilingual local retrieval. Similarity is not probability."""
import re
import unicodedata
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

ARTICLES=[
("KB-101","Access","Account locked","Cannot sign in account locked password login reset credentials authentication MFA", "No puedo iniciar sesión cuenta bloqueada contraseña acceso credenciales autenticación segundo factor", "Verify identity through the approved process; contact the access team."),
("KB-102","Access","Permissions request","Permission denied access forbidden missing role unauthorized folder", "Permiso denegado acceso prohibido carpeta sin autorización rol", "Confirm the requested resource and obtain the owner's approval."),
("KB-201","Network","VPN connection","VPN tunnel connection timeout remote network disconnect", "VPN conexión remota túnel desconecta tiempo agotado", "Record network status and route the incident to networking."),
("KB-202","Network","Connectivity issue","Internet wifi wireless DNS ethernet network unreachable connection slow", "Internet wifi inalámbrico DNS red conexión lenta sin señal", "Check scope and connection status; collect diagnostic details."),
("KB-301","Hardware","Printer issue","Printer paper jam print queue offline toner scanner", "Impresora atasco papel cola impresión tóner escáner", "Check device status and note hardware identifiers."),
("KB-302","Hardware","Computer peripheral","Monitor screen keyboard mouse docking station laptop battery damaged", "Monitor pantalla teclado ratón mouse portátil batería daño físico", "Check physical connections and route to endpoint support."),
("KB-401","Software","Email application","Outlook email inbox sync crash calendar application error", "Outlook correo bandeja sincronización aplicación calendario error", "Collect the application version and error message."),
("KB-402","Software","Application failure","Software application install update crash freeze spreadsheet Excel", "Software aplicación instalar actualización se cierra congela hoja Excel", "Record reproduction steps and application version."),
("KB-501","Security","Suspicious communication","Phishing suspicious email attachment malicious link malware ransomware", "Phishing correo sospechoso adjunto enlace malicioso malware ransomware", "Do not open the attachment. Follow the organization's security reporting procedure."),
("KB-502","Security","Security alert","Compromised account leaked credentials unusual login stolen device security incident", "Cuenta comprometida credenciales filtradas acceso extraño dispositivo robado incidente seguridad", "Preserve details and contact the designated security team."),
]
VEC=TfidfVectorizer(strip_accents="unicode",lowercase=True,ngram_range=(1,2),sublinear_tf=True)
DOCS=VEC.fit_transform([" ".join(a[2:5]) for a in ARTICLES])
SECURITY=re.compile(r"\b(phishing|ransomware|malware|compromised account|cuenta comprometida|malicious link|enlace malicioso|credenciales filtradas)\b")

def normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKD",text.lower()) if not unicodedata.combining(c))

def suggest(title,description,impact,articles=None):
    query=normalize(title+" "+description)
    corpus=ARTICLES if articles is None else articles
    if corpus:
        if articles is None:
            vectorizer,docs=VEC,DOCS
        else:
            vectorizer=TfidfVectorizer(strip_accents="unicode",lowercase=True,ngram_range=(1,2),sublinear_tf=True)
            try:
                docs=vectorizer.fit_transform([" ".join(a[2:5]) for a in corpus])
            except ValueError as exc:
                if "empty vocabulary" not in str(exc):raise
                corpus=[]
        if corpus:
            scores=cosine_similarity(vectorizer.transform([query]),docs)[0]
            ranking=sorted(range(len(corpus)),key=lambda i:(-scores[i],corpus[i][0]))
            top=ranking[0];best=float(scores[top])
            alternative=max((float(scores[i]) for i in ranking if corpus[i][1]!=corpus[top][1]),default=0)
    if not corpus:
        ranking=[];best=alternative=0.0;top=None
    margin=best-alternative
    security=bool(SECURITY.search(query))
    abstain=best<0.18 or margin<0.035
    category="Security" if security else ("General" if abstain else corpus[top][1])
    priority="Critical" if security or impact=="organization" else ("High" if impact=="team" else "Normal")
    reasons=["explicit security phrase"] if security else (["low similarity or ambiguous category"] if abstain else ["top knowledge article and category margin"])
    reasons.append("reported impact: "+impact)
    return {"category":category,"priority":priority,"abstained":abstain and not security,
            "top_similarity":round(best,4),"category_margin":round(margin,4),"reasons":reasons,
            "matches":[{"id":a[0],"category":a[1],"title":a[2],"similarity":round(float(scores[i]),4),"guidance":a[5],**({"revision":a[6]} if len(a)>6 else {})}
                       for i in ranking[:3] if scores[i]>=0.08 for a in [corpus[i]]]}
