"""أسماء الفرق بالعربي لنتائج الكرة. المصدر (ESPN) يرسل الأسماء بالإنجليزي، فنترجم المشهورة،
واللي مو موجود هنا يطلع باسمه الإنجليزي (أضمن من ترجمة غلط).

المفتاح يتطبّع: حروف صغيرة بدون مسافات/شرطات/نقاط («Al-Hilal» و«Al Hilal» نفس الشي)."""
from __future__ import annotations

import re

_RAW = {
    # ── إنجلترا ──
    "Arsenal": "أرسنال", "Aston Villa": "أستون فيلا", "Bournemouth": "بورنموث", "AFC Bournemouth": "بورنموث",
    "Brentford": "برينتفورد", "Brighton & Hove Albion": "برايتون", "Brighton": "برايتون", "Burnley": "بيرنلي",
    "Chelsea": "تشيلسي", "Crystal Palace": "كريستال بالاس", "Everton": "إيفرتون", "Fulham": "فولهام",
    "Leeds United": "ليدز يونايتد", "Leicester City": "ليستر سيتي", "Liverpool": "ليفربول",
    "Manchester City": "مانشستر سيتي", "Manchester United": "مانشستر يونايتد", "Newcastle United": "نيوكاسل",
    "Nottingham Forest": "نوتنغهام فورست", "Southampton": "ساوثهامبتون", "Sunderland": "سندرلاند",
    "Tottenham Hotspur": "توتنهام", "West Ham United": "وست هام", "Wolverhampton Wanderers": "وولفرهامبتون",
    "Ipswich Town": "إيبسويتش",
    # ── إسبانيا ──
    "Real Madrid": "ريال مدريد", "Barcelona": "برشلونة", "Atlético Madrid": "أتلتيكو مدريد",
    "Atletico Madrid": "أتلتيكو مدريد", "Athletic Club": "أتلتيك بلباو", "Real Sociedad": "ريال سوسيداد",
    "Real Betis": "ريال بيتيس", "Sevilla": "إشبيلية", "Valencia": "فالنسيا", "Villarreal": "فياريال",
    "Girona": "جيرونا", "Celta Vigo": "سيلتا فيغو", "Osasuna": "أوساسونا", "Getafe": "خيتافي",
    "Mallorca": "مايوركا", "Rayo Vallecano": "رايو فاييكانو", "Espanyol": "إسبانيول", "Alavés": "ألافيس",
    "Alaves": "ألافيس", "Levante": "ليفانتي", "Elche": "إلتشي", "Real Oviedo": "ريال أوفييدو",
    "Las Palmas": "لاس بالماس", "Leganés": "ليغانيس",
    # ── إيطاليا ──
    "Juventus": "يوفنتوس", "Internazionale": "إنتر ميلان", "Inter Milan": "إنتر ميلان", "AC Milan": "ميلان",
    "Napoli": "نابولي", "AS Roma": "روما", "Roma": "روما", "Lazio": "لاتسيو", "Atalanta": "أتالانتا",
    "Fiorentina": "فيورنتينا", "Bologna": "بولونيا", "Torino": "تورينو", "Udinese": "أودينيزي",
    "Genoa": "جنوى", "Como": "كومو", "Cagliari": "كالياري", "Lecce": "ليتشي", "Parma": "بارما",
    "Hellas Verona": "فيرونا", "Sassuolo": "ساسولو", "Cremonese": "كريمونيزي", "Pisa": "بيزا",
    # ── ألمانيا ──
    "Bayern Munich": "بايرن ميونخ", "Borussia Dortmund": "بوروسيا دورتموند", "Bayer Leverkusen": "باير ليفركوزن",
    "RB Leipzig": "لايبزيغ", "Eintracht Frankfurt": "آينتراخت فرانكفورت", "VfB Stuttgart": "شتوتغارت",
    "Borussia Mönchengladbach": "مونشنغلادباخ", "Borussia Monchengladbach": "مونشنغلادباخ",
    "VfL Wolfsburg": "فولفسبورغ", "SC Freiburg": "فرايبورغ", "Werder Bremen": "فيردر بريمن",
    "TSG Hoffenheim": "هوفنهايم", "1. FC Union Berlin": "يونيون برلين", "Union Berlin": "يونيون برلين",
    "Mainz": "ماينز", "FC Augsburg": "أوغسبورغ", "1. FC Köln": "كولن", "Hamburg SV": "هامبورغ",
    "St. Pauli": "سانت باولي", "1. FC Heidenheim 1846": "هايدنهايم",
    # ── فرنسا ──
    "Paris Saint-Germain": "باريس سان جيرمان", "Marseille": "مارسيليا", "Lyon": "ليون", "Monaco": "موناكو",
    "AS Monaco": "موناكو", "Lille": "ليل", "Nice": "نيس", "Lens": "لانس", "Rennes": "رين",
    "Stade Rennais": "رين", "Strasbourg": "ستراسبورغ", "Nantes": "نانت", "Toulouse": "تولوز",
    "Brest": "بريست", "Stade Brestois": "بريست", "Auxerre": "أوكسير", "Angers": "أنجيه", "Le Havre": "لوهافر",
    "Lorient": "لوريان", "Metz": "ميتز", "Paris FC": "باريس إف سي",
    # ── أوروبا (أبطال/الدوري الأوروبي) ──
    "Benfica": "بنفيكا", "FC Porto": "بورتو", "Porto": "بورتو", "Sporting CP": "سبورتينغ لشبونة",
    "Braga": "براغا", "Ajax": "أياكس", "PSV Eindhoven": "آيندهوفن", "Feyenoord": "فينورد", "Celtic": "سلتيك",
    "Rangers": "رينجرز", "Galatasaray": "غلطة سراي", "Fenerbahce": "فنربخشة", "Fenerbahçe": "فنربخشة",
    "Besiktas": "بشكتاش", "Club Brugge": "كلوب بروج", "Shakhtar Donetsk": "شاختار دونيتسك",
    "Red Bull Salzburg": "سالزبورغ", "Olympiacos": "أولمبياكوس", "Slavia Prague": "سلافيا براغ",
    "Dinamo Zagreb": "دينامو زغرب", "Young Boys": "يونغ بويز", "Copenhagen": "كوبنهاغن",
    "FC Copenhagen": "كوبنهاغن", "Bodo/Glimt": "بودو غليمت", "Qarabag": "قره باغ",
    # ── السعودية ──
    "Al Hilal": "الهلال", "Al Nassr": "النصر", "Al Ittihad": "الاتحاد", "Al Ahli": "الأهلي",
    "Al Ahli Saudi": "الأهلي", "Al Shabab": "الشباب", "Al Ettifaq": "الاتفاق", "Al Taawoun": "التعاون",
    "Al Fateh": "الفتح", "Al Fayha": "الفيحاء", "Al Khaleej": "الخليج", "Al Raed": "الرائد",
    "Al Riyadh": "الرياض", "Al Okhdood": "الأخدود", "Al Qadsiah": "القادسية", "Al Kholood": "الخلود",
    "Al Najma": "النجمة", "Al Hazem": "الحزم", "Damac": "ضمك", "Abha": "أبها", "Al Wehda": "الوحدة",
    "Al Orobah": "العروبة", "NEOM": "نيوم", "Neom": "نيوم", "Al Tai": "الطائي", "Al Feiha": "الفيحاء",
    # ── قطر والإمارات وآسيا ──
    "Al Sadd": "السد", "Al-Gharafa": "الغرافة", "Al Duhail": "الدحيل", "Al Rayyan": "الريان",
    "Al Wakrah": "الوكرة", "Al Ain": "العين", "Shabab Al Ahli": "شباب الأهلي", "Al Wahda": "الوحدة الإماراتي",
    "Al Sharjah": "الشارقة", "Sharjah": "الشارقة", "Al Jazira": "الجزيرة", "Esteghlal": "الاستقلال",
    "Persepolis": "بيرسبوليس", "Tractor": "تراكتور", "Al Shorta": "الشرطة", "Al-Zawraa": "الزوراء",
    "Pakhtakor": "باختاكور", "Ulsan HD": "أولسان", "Kawasaki Frontale": "كاواساكي فرونتال",
    "Yokohama F. Marinos": "يوكوهاما مارينوس", "Vissel Kobe": "فيسيل كوبي", "Buriram United": "بوريرام",
    "Johor Darul Ta'zim": "جوهور دار التعظيم", "Shanghai Port": "شنغهاي بورت",
    # ── منتخبات ──
    "Yemen": "اليمن", "Saudi Arabia": "السعودية", "Qatar": "قطر", "United Arab Emirates": "الإمارات",
    "Kuwait": "الكويت", "Bahrain": "البحرين", "Oman": "عُمان", "Iraq": "العراق", "Jordan": "الأردن",
    "Syria": "سوريا", "Lebanon": "لبنان", "Palestine": "فلسطين", "Egypt": "مصر", "Morocco": "المغرب",
    "Algeria": "الجزائر", "Tunisia": "تونس", "Libya": "ليبيا", "Sudan": "السودان", "Mauritania": "موريتانيا",
    "Iran": "إيران", "Japan": "اليابان", "South Korea": "كوريا الجنوبية", "Korea Republic": "كوريا الجنوبية",
    "Australia": "أستراليا", "China PR": "الصين", "China": "الصين", "Uzbekistan": "أوزبكستان",
    "India": "الهند", "Indonesia": "إندونيسيا", "Thailand": "تايلاند", "Vietnam": "فيتنام",
    "Brazil": "البرازيل", "Argentina": "الأرجنتين", "Uruguay": "الأوروغواي", "Colombia": "كولومبيا",
    "Chile": "تشيلي", "Peru": "بيرو", "Ecuador": "الإكوادور", "Paraguay": "باراغواي", "Mexico": "المكسيك",
    "United States": "أمريكا", "USA": "أمريكا", "Canada": "كندا", "England": "إنجلترا", "France": "فرنسا",
    "Germany": "ألمانيا", "Spain": "إسبانيا", "Italy": "إيطاليا", "Portugal": "البرتغال",
    "Netherlands": "هولندا", "Belgium": "بلجيكا", "Croatia": "كرواتيا", "Switzerland": "سويسرا",
    "Denmark": "الدنمارك", "Sweden": "السويد", "Norway": "النرويج", "Poland": "بولندا", "Austria": "النمسا",
    "Turkey": "تركيا", "Türkiye": "تركيا", "Scotland": "اسكتلندا", "Wales": "ويلز", "Serbia": "صربيا",
    "Ukraine": "أوكرانيا", "Senegal": "السنغال", "Nigeria": "نيجيريا", "Ghana": "غانا",
    "Cameroon": "الكاميرون", "Ivory Coast": "كوت ديفوار", "Côte d'Ivoire": "كوت ديفوار",
    "South Africa": "جنوب أفريقيا", "Mali": "مالي",
}


def _key(name: str) -> str:
    return re.sub(r"[^0-9a-zà-ÿ]", "", (name or "").lower())


NAMES = {_key(english): arabic for english, arabic in _RAW.items()}


def arabic_team(team: dict) -> str:
    """اسم الفريق بالعربي لو معروف، وإلا اسمه الإنجليزي من المصدر."""
    for field in ("displayName", "shortDisplayName", "name", "location"):
        found = NAMES.get(_key(team.get(field) or ""))
        if found:
            return found
    return team.get("displayName") or team.get("shortDisplayName") or team.get("name") or "؟"
