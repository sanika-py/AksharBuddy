"""Deterministic checks extracted from AksharBuddy V5.1 Cell 7.

Copied verbatim from sanika-py/IndicBART/guards.py (commit 42d0f0e27b4a3dae1f0dd8795215cde63a236189).
"""
import unicodedata,re
from difflib import SequenceMatcher
def norm(s):
    t=unicodedata.normalize('NFC',str(s)).casefold().replace('़','')
    return ' '.join(''.join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in t).split())
def plain(s):return ''.join(c for c in norm(s) if unicodedata.category(c)[0] in 'LMN')
def sim(x,y):return SequenceMatcher(None,plain(x),plain(y),autojunk=False).ratio()
def nums(s):return re.findall(r'\d+(?:[.,]\d+)*',norm(s))
MONTH={w:i for i,g in enumerate(['january जनवरी जानेवारी','february फरवरी फेब्रुवारी','march मार्च','april अप्रैल एप्रिल','may मई मे','june जून','july जुलाई जुलै','august अगस्त ऑगस्ट','september सितंबर सितम्बर सप्टेंबर','october अक्टूबर ऑक्टोबर','november नवंबर नवम्बर नोव्हेंबर','december दिसंबर दिसम्बर डिसेंबर'],1) for w in g.split()}
def dates(s):
    s=norm(s)
    p='|'.join(sorted(MONTH,key=len,reverse=True))
    d=[(int(n),MONTH[m]) for n,m in re.findall(r'(?<!\d)(\d{1,2})\s+('+p+r')(?:पासून|नंतरही|नंतर)?(?=$|[\s.,:;।!?/—-])',s)]
    return d+re.findall(r'\b\d{1,4}[-/]\d{1,2}[-/]\d{1,4}\b',s)
def parts(s):return [x.strip() for x in re.split(r'[।!?]+|\.(?=\s|$)',norm(s)) if x.strip()]
def sentlen(s):return max([len(p.split()) for p in parts(s)]+[0])
def features(s):
    s=norm(s)
    def has(p):return bool(re.search(p,s))
    upper=has(r'at most|up to|maximum|no more than|not (?:be )?(?:more than|exceed)|cannot exceed|or fewer|ज्यादा से ज्यादा|अधिकतम|से (?:अधिक|ज्यादा) नहीं|जास्तीत जास्त|कमाल|पेक्षा (?:अधिक|जास्त) (?:नस|नाही)')
    t=re.sub(r'no more than|not exceed|cannot exceed|not (?:be )?more than|से (?:अधिक|ज्यादा) नहीं|पेक्षा (?:अधिक|जास्त) (?:नसावे|नसावी|नाही)','',s)
    neg=bool(re.search(r"\b(?:no|not|never|unable|cannot|neither|nor|without)\b|n['’]t\b|नहीं|नही(?:\s|$)|नाही|नसत|नसले|नसेल|नसून|नव्ह|नको|(?:^|\s)(?:न|मत)(?=\s|$)",t))
    return dict(negation=neg,limit=upper,
        uncertainty=has(r'\b(?:might|perhaps|probably|possibly|proposed|likely|may(?!\s*\d))\b|शायद|संभावना|शक्यता|कदाचित|प्रस्तावित') if not dates(s) and not upper else has(r'\b(?:might|perhaps|probably|possibly|proposed|likely)\b|शायद|संभावना|शक्यता|कदाचित'),
        obligation=has(r'\b(?:must|required|mandatory|compulsory|have to|need to)\b|अनिवार्य|जरूरी|आवश्यक|होना होगा|बंधनकारक|गरजेचे|लागेल') if not upper else False,
        next_month=has(r'next month|अगले (?:महीने|माह)|आगामी माह|पुढ(?:ील|च्या) महिन'),
        next_week=has(r'next week|अगले (?:हफ्ते|सप्ताह)|आगामी सप्ताह|पुढ(?:ील|च्या) आठवड'),
        decision=has(r'\bdecided\b|निर्णय|फैसला|ठरवले'))
def screen(x,y,lang):
    a,b=features(x),features(y)
    f=[k for k in a if a[k]!=b[k]]
    if nums(x)!=nums(y):f.append('numbers_or_order')
    if dates(x)!=dates(y):f.append('dates')
    if x.count('₹')!=y.count('₹') or x.count('%')!=y.count('%'):f.append('units')
    if not plain(y):f.append('empty')
    if not re.search('[a-zA-Z]' if lang=='en' else '[अ-ह]',y):f.append('script')
    if len(set(parts(y)))<len(parts(y)):f.append('repeat')
    if not .45<=len(plain(y))/max(1,len(plain(x)))<=1.65:f.append('length')
    return f

def signature(text):
    t=norm(text)
    def find(rx):return tuple(re.findall(rx,t))
    t=t.replace('शेष देय','बाकी देय').replace('प्रा प्त','प्राप्त').replace('thr ough','through')
    t=t.replace('न झाल्यास','नसेल तर').replace('was unable to','could not').replace('were unable to','could not')
    t=t.replace('प्रत्येक दौर','हर दौर').replace('पेक्षा अधिक','पेक्षा जास्त').replace('से अधिक','से ज्यादा')
    t=t.replace('अंतिम वैध दिवस','शेवटचा वैध दिवस').replace('effective','starting')
    return {
      'number_currency_order':find(r'[₹$%€]|\d+(?:[.,:/-]\d+)*'),
      'time_units':find(r'\b(?:am|pm|minutes?|hours?|days?|weeks?|months?|years?)\b|सुबह|शाम|रात्री|सकाळी|दोपहर|मिनट|मिनिटे|तास|घंटे'),
      'date_role':find(r'\b(?:from|through|till|until|starting|before|after)\b|शेवटचा वैध दिवस|अंतिम मान्य दिन|पासून|नंतर'),
      'negation':find(r"\b(?:no|never|not|neither|without|cannot|unable|unavailable)\b|n['’]t|नहीं|नाही|नसेल|नसावी|नसून|नव्ह|(?<!\S)न(?=\s)"),
      'condition':find(r'\b(?:if|unless|provided|unavailable)\b|की स्थिति में|यदि|अगर|उपलब्ध|नसेल तर|झाल्यास'),
      'quantifier':find(r'\b(?:each|every|all|only|at least|at most|exceed)\b|हर दौर|प्रत्येक|से ज्यादा|पेक्षा जास्त|से कम|पेक्षा कमी'),
      'payment':find(r'\b(?:paid|received|due|monthly|balance|refund)\b|प्राप्त राशि|बाकी देय|हर महीने|खरीद राशि|जमा|दरमहा'),
      'modality':find(r'\b(?:must|might|may|could|should)\b|शक्यता|संभावना|शायद|सकती है')}

def problems(x,y,language):
    flags=screen(x,y,language)
    a,b=signature(x),signature(y)
    flags.extend(k for k in a if a[k]!=b[k])
    def written(s):
        return re.findall(r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|hundred|thousand|million)\b|(?<!\S)(?:एक|दो|दोन|तीन|चार|पाच|पाँच|छह|सहा|सात|आठ|नौ|नऊ|दस|दहा|सौ|शंभर|हजार)(?=[\s,।.!?]|$)",norm(s))
    if written(x)!=written(y): flags.append('written_quantity')
    return flags
