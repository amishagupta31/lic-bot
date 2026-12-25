"""Is a place close enough to Karnal to be worth a call?

The flow used to drop anyone who tapped "Doosra district". Plenty of them live
in Gharaunda or Panipat — half an hour away — and were being thrown out for
living on the wrong side of a district line. So the bot now asks which place,
and only the genuinely far ones are turned away.

There is no geocoding here on purpose: a lookup would mean a network call, an
API key and a failure mode in the middle of a customer conversation. Instead
this is a curated list of what is within roughly 50 km of Karnal and what is
plainly outside it. Anything the list does not recognise comes back UNKNOWN,
and the caller asks the person directly rather than guessing.
"""

import difflib
import re

NEAR = 'near'
FAR = 'far'
UNKNOWN = 'unknown'

_DEV = r'\u0900-\u097F'
_PUNCT_RE = re.compile(rf'[^\w\s{_DEV}]', re.UNICODE)

# Within ~50 km of Karnal: the whole of Karnal district, plus the nearer
# towns of Panipat, Kurukshetra, Kaithal, Jind and Yamunanagar districts.
_NEAR_PLACES = {
    # Karnal district
    'karnal', 'करनाल', 'kurnal', 'karnaal',
    'gharaunda', 'घरौंडा', 'garhaunda',
    'taraori', 'तरावड़ी', 'tarawari', 'tarori', 'taraudi', 'tarawadi',
    'nilokheri', 'नीलोखेड़ी', 'nilokhedi',
    'indri', 'इंद्री',
    'nissing', 'निसिंग', 'nisang',
    'assandh', 'असंध', 'asandh',
    'ballah', 'बल्लाह',
    'kunjpura', 'कुंजपुरा',
    'munak', 'मुनक',
    'jundla', 'जुंडला',
    'salwan', 'सलवान',
    'sambhli', 'सांभली',
    'padha', 'nigdhu', 'gagsina', 'kutail', 'bastara', 'madhuban',
    'kachhwa', 'kalram', 'rambha', 'dachar', 'jhanjhari',
    # Panipat district, nearer half
    'panipat', 'पानीपत', 'paanipat', 'panipath',
    'israna', 'इसराना',
    'madlauda', 'मडलौडा',
    'bapoli', 'बापौली',
    'samalkha', 'समालखा',
    'sanoli', 'sanauli', 'babail',
    # Kurukshetra district, nearer half
    'kurukshetra', 'कुरुक्षेत्र', 'kurushetra', 'kurukshtra',
    'thanesar', 'थानेसर',
    'ladwa', 'लाडवा',
    'shahabad', 'शाहाबाद', 'shahbad',
    'ismailabad', 'इस्माईलाबाद',
    'babain', 'बबैन',
    'pipli', 'पिपली',
    # Kaithal district, nearer half
    'kaithal', 'कैथल', 'kythal',
    'pundri', 'पुंडरी',
    'rajound', 'राजौंद', 'rajaund',
    'siwan', 'सीवन',
    'dhand', 'ढांड',
    # Jind district, nearer half
    'safidon', 'सफीदों',
    'pillukhera', 'पिल्लूखेड़ा',
    # Yamunanagar district, nearer half
    'radaur', 'रादौर',
}

# Plainly outside the catchment. Named explicitly so a common answer is
# settled without bothering the person with an extra question.
_FAR_PLACES = {
    # Rest of Haryana
    'sonipat', 'सोनीपत', 'sonepat', 'gohana', 'गोहाना',
    'rohtak', 'रोहतक', 'jhajjar', 'झज्जर', 'bahadurgarh', 'बहादुरगढ़',
    'gurgaon', 'गुड़गांव', 'gurugram', 'गुरुग्राम',
    'faridabad', 'फरीदाबाद', 'palwal', 'पलवल', 'ballabgarh',
    'nuh', 'नूंह', 'mewat', 'मेवात', 'hodal',
    'rewari', 'रेवाड़ी', 'narnaul', 'नारनौल', 'mahendragarh', 'महेंद्रगढ़',
    'bhiwani', 'भिवानी', 'dadri', 'charkhi',
    'hisar', 'हिसार', 'hissar', 'fatehabad', 'फतेहाबाद', 'sirsa', 'सिरसा',
    'jind', 'जींद', 'narwana', 'नरवाना', 'julana', 'जुलाना', 'uchana',
    'kalayat', 'कलायत', 'guhla', 'cheeka', 'चीका',
    'ambala', 'अंबाला', 'ambaala', 'naraingarh', 'barara',
    'yamunanagar', 'यमुनानगर', 'yamuna nagar', 'jagadhri', 'जगाधरी',
    'chhachhrauli', 'bilaspur', 'sadhaura', 'pehowa', 'पेहोवा',
    'panchkula', 'पंचकूला', 'kalka', 'कालका', 'pinjore',
    'chandigarh', 'चंडीगढ़', 'mohali', 'मोहाली', 'zirakpur',
    # Other states, the ones that actually turn up
    'delhi', 'दिल्ली', 'new delhi', 'ncr', 'noida', 'नोएडा', 'ghaziabad', 'गाजियाबाद',
    'punjab', 'पंजाब', 'ludhiana', 'लुधियाना', 'amritsar', 'अमृतसर',
    'jalandhar', 'जालंधर', 'patiala', 'पटियाला', 'bathinda', 'rajpura',
    'rajasthan', 'राजस्थान', 'jaipur', 'जयपुर', 'alwar', 'अलवर', 'bikaner', 'jodhpur',
    'up', 'uttar pradesh', 'उत्तर प्रदेश', 'meerut', 'मेरठ',
    'saharanpur', 'सहारनपुर', 'muzaffarnagar', 'मुजफ्फरनगर',
    'shamli', 'शामली', 'baghpat', 'बागपत', 'bijnor', 'बिजनौर',
    'lucknow', 'लखनऊ', 'kanpur', 'कानपुर', 'agra', 'आगरा', 'bareilly', 'बरेली',
    'varanasi', 'वाराणसी', 'prayagraj', 'allahabad', 'gorakhpur', 'aligarh',
    'bihar', 'बिहार', 'patna', 'पटना', 'muzaffarpur', 'gaya', 'darbhanga',
    'jharkhand', 'ranchi', 'bengal', 'kolkata', 'कोलकाता',
    'mumbai', 'मुंबई', 'pune', 'पुणे', 'nagpur', 'maharashtra', 'महाराष्ट्र',
    'bangalore', 'bengaluru', 'बेंगलुरु', 'karnataka', 'hyderabad', 'हैदराबाद',
    'chennai', 'चेन्नई', 'kerala', 'gujarat', 'गुजरात', 'ahmedabad', 'surat',
    'madhya pradesh', 'मध्य प्रदेश', 'bhopal', 'indore', 'gwalior',
    'uttarakhand', 'उत्तराखंड', 'dehradun', 'देहरादून', 'haridwar', 'हरिद्वार',
    'roorkee', 'रुड़की', 'himachal', 'हिमाचल', 'shimla', 'solan', 'nahan',
    'kashmir', 'jammu', 'assam', 'odisha', 'nepal', 'नेपाल',
}

_MULTIWORD_NEAR = tuple(p for p in _NEAR_PLACES if ' ' in p)
_MULTIWORD_FAR = tuple(p for p in _FAR_PLACES if ' ' in p)

# Tokens too short or too common to fuzzy-match safely
_NO_FUZZY = {'up', 'ncr', 'gaya', 'dadri', 'uchana', 'nuh'}
_FUZZY_NEAR = tuple(p for p in _NEAR_PLACES if ' ' not in p and len(p) >= 5)
_FUZZY_FAR = tuple(p for p in _FAR_PLACES
                   if ' ' not in p and len(p) >= 5 and p not in _NO_FUZZY)

# Words that are not place names, so they never reach the fuzzy matcher
_FILLER = {
    'se', 'hun', 'hoon', 'ho', 'hai', 'hain', 'main', 'mai', 'me', 'mein',
    'ka', 'ki', 'ke', 'ko', 'par', 'aur', 'ji', 'district', 'zila', 'zilla',
    'jila', 'tehsil', 'gaon', 'gaaon', 'village', 'city', 'sheher', 'shehar',
    'pass', 'paas', 'near', 'nazdeek', 'raha', 'rahi', 'rehta', 'rehti',
    'from', 'i', 'am', 'my', 'is', 'in', 'at', 'the', 'and', 'live', 'lives',
    'living', 'haryana', 'हरियाणा',
}


def _tokens(text):
    cleaned = _PUNCT_RE.sub(' ', (text or '').lower())
    return [t for t in cleaned.split() if t and t not in _FILLER]


def _fuzzy_hit(token, candidates):
    if len(token) < 5 or token in _NO_FUZZY:
        return False
    return bool(difflib.get_close_matches(token, candidates, n=1, cutoff=0.80))


def classify_place(text):
    """NEAR, FAR or UNKNOWN for a free-text place name.

    UNKNOWN is the honest answer for anything unlisted — a village the list has
    never heard of is far more likely to be a neighbouring hamlet than a reason
    to turn someone away, so the caller asks instead of deciding.
    """
    lowered = _PUNCT_RE.sub(' ', (text or '').lower())
    tokens = _tokens(text)
    if not tokens:
        return UNKNOWN

    near = any(p in lowered for p in _MULTIWORD_NEAR)
    far = any(p in lowered for p in _MULTIWORD_FAR)

    for token in tokens:
        if token in _NEAR_PLACES:
            near = True
        elif token in _FAR_PLACES:
            far = True
        elif _fuzzy_hit(token, _FUZZY_NEAR):
            near = True
        elif _fuzzy_hit(token, _FUZZY_FAR):
            far = True

    if near and not far:
        return NEAR
    if far and not near:
        return FAR
    # Both, or neither: "Karnal ke paas, Jind side" is a question for them.
    return UNKNOWN
