"""Explainable local NLP: TF-IDF retrieval, category voting and urgency rules."""
from dataclasses import dataclass
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import re
@dataclass(frozen=True)
class Article:
    id:str
    category:str
    title:str
    search:str
    steps:tuple[str,...]
ARTICLES=[
 Article('KB-101','Access','Account locked or password reset','locked account password login sign in credential reset cannot authenticate access blocked forgot password',('Verify the user identity using the approved process.','Use the organization\'s password reset portal; never request the user password.','Confirm access and document the resolution.')),
 Article('KB-102','Access','Multi-factor authentication issue','mfa authenticator token code verification second factor mobile authentication approval push',('Check whether the registered MFA device is available.','Use the approved identity recovery procedure if required.','Test sign-in after the account is recovered.')),
 Article('KB-201','Network','Wi-Fi or network connectivity','internet wifi wireless ethernet connection offline network disconnect slow connectivity router ip',('Check whether other devices have connectivity.','Verify the device is connected to the expected network.','Gather network diagnostics and escalate if the problem affects multiple users.')),
 Article('KB-202','Network','VPN connection troubleshooting','vpn remote access tunnel connection corporate network remote work disconnect timeout',('Confirm basic internet connectivity.','Verify the approved VPN client and current configuration.','Capture the error message without exposing credentials and contact network support.')),
 Article('KB-301','Hardware','Unresponsive computer or peripheral','computer laptop pc freezes black screen power keyboard mouse monitor display device peripheral hardware',('Confirm the device has power and connected cables.','Check whether the issue follows the peripheral or workstation.','Record device details and escalate persistent hardware faults.')),
 Article('KB-302','Hardware','Printer and scanner troubleshooting','printer printing print jam paper scanner toner queue offline device',('Check the printer power and paper status.','Verify the correct print queue and retry a test page.','Escalate persistent hardware or driver errors.')),
 Article('KB-401','Software','Application crash or installation issue','application app software crash error update install program launch freeze bug failed',('Record app version, operating system and exact error.','Check approved updates and known incidents.','Reproduce using non-sensitive data and escalate with diagnostics.')),
 Article('KB-402','Software','Email and collaboration application issue','outlook email mail microsoft teams office calendar inbox message sync meeting documents',('Check the service status and connectivity.','Confirm the user is using the supported application version.','Capture the error and test the approved web alternative.')),
 Article('KB-501','Security','Suspicious email or potential phishing','phishing suspicious email malicious attachment unsafe link scam malware ransomware compromised alert virus breach',('Do not open links or attachments.','Report using the approved security channel and retain relevant evidence.','Follow the security team instructions; do not independently investigate on a production system.')),
 Article('KB-502','Security','Potential unauthorized access','unauthorized login unknown device suspicious activity stolen account breach hacked security',('Escalate promptly to the security team.','Avoid sharing secrets or sensitive logs in the ticket.','Follow the approved incident containment procedure.')),
]
SAMPLES=[
 ('password reset cannot log in to account','Access'),('locked out account sign in denied','Access'),('authenticator code not arriving mfa','Access'),
 ('wifi internet disconnected all network','Network'),('vpn tunnel remote connection failed','Network'),('ethernet network slow cannot connect','Network'),
 ('monitor black screen keyboard not responding','Hardware'),('printer paper jam toner offline','Hardware'),('laptop power battery not charging','Hardware'),
 ('application crashes when opening software','Software'),('outlook email not syncing teams error','Software'),('software update install failed','Software'),
 ('phishing email suspicious malicious link','Security'),('unauthorized access unknown login compromised','Security'),('ransomware malware infection security breach','Security'),
]
vectorizer=TfidfVectorizer(ngram_range=(1,2),sublinear_tf=True,stop_words='english')
corpus=[a.search+' '+a.title for a in ARTICLES]+[s for s,_ in SAMPLES]
matrix=vectorizer.fit_transform(corpus)
def analyze(text:str,impact:str='individual')->dict:
    query=vectorizer.transform([text])
    scores=cosine_similarity(query,matrix)[0]
    article_scores=scores[:len(ARTICLES)]
    candidates=sorted(zip(ARTICLES,article_scores),key=lambda x:x[1],reverse=True)
    category_scores={}
    for a,score in candidates: category_scores[a.category]=max(category_scores.get(a.category,0.0),float(score))
    for (_,cat),score in zip(SAMPLES,scores[len(ARTICLES):]): category_scores[cat]=max(category_scores.get(cat,0.0),float(score))
    cat,confidence=max(category_scores.items(),key=lambda x:x[1])
    if confidence<0.08: cat='General'
    critical=bool(re.search(r'\b(ransomware|breach|compromised|phishing|malware|unauthorized|security incident)\b',text,re.I))
    priority='Critical' if critical or impact=='organization' else 'High' if impact=='team' else 'Normal'
    matched=[dict(id=a.id,category=a.category,title=a.title,similarity=round(float(score),3),steps=list(a.steps)) for a,score in candidates[:3] if score>=0.08]
    return {'category':cat,'priority':priority,'similarity':round(confidence,3),'articles':matched,'needs_review':confidence<0.18 or priority=='Critical','method':'TF-IDF cosine similarity + impact/security rules'}
