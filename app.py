import os
import sys

# UTF-8 fix for Windows console
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

# Set working directory to the folder containing this file
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from flask import Flask, render_template, jsonify, request, send_from_directory

app = Flask(__name__)

# Çeviri cache (bellek içi)
_ceviri_cache = {}

def _google_cevir(text, src='en', dest='tr'):
    """GoogleTranslator ile tek metin çevir, hata olursa orijinali dön."""
    if not text or not text.strip():
        return text
    key = (text, src, dest)
    if key in _ceviri_cache:
        return _ceviri_cache[key]
    try:
        from deep_translator import GoogleTranslator
        result = GoogleTranslator(source=src, target=dest).translate(text)
        _ceviri_cache[key] = result or text
        return _ceviri_cache[key]
    except Exception as e:
        print(f'Çeviri hatası: {e}')
        return text

@app.route('/')
def index():
    return render_template('index.html')

# İngilizce → Türkçe çeviri (yemek isimleri, malzemeler, talimatlar)
@app.route('/cevir', methods=['POST'])
def cevir():
    data = request.get_json() or {}
    texts = data.get('texts', [])
    if not texts:
        return jsonify({'translated': []})

    # Cache'de olmayan metinleri bul
    need = [(i, t) for i, t in enumerate(texts) if t and t.strip() and t not in _ceviri_cache]

    if need:
        try:
            from deep_translator import GoogleTranslator
            batch_texts = [t for _, t in need]
            results = GoogleTranslator(source='en', target='tr').translate_batch(batch_texts)
            for (i, orig), tr in zip(need, results):
                _ceviri_cache[orig] = tr or orig
        except Exception as e:
            print(f'Batch çeviri hatası: {e}')
            # Tek tek dene
            for _, t in need:
                _google_cevir(t)

    translated = [_ceviri_cache.get(t, t) if t else t for t in texts]
    return jsonify({'translated': translated})

# Stub: Spoonacular search (returns empty; TheMealDB is used directly via JS)
@app.route('/api/spoonacular/search')
def spoonacular_search():
    return jsonify({'recipes': []})

# Stub: Spoonacular recipe detail
@app.route('/api/spoonacular/get')
def spoonacular_get():
    return jsonify({'recipe': None})


# ── PWA ──────────────────────────────────────────
@app.route('/manifest.json')
def pwa_manifest():
    return send_from_directory(app.static_folder, 'manifest.json',
                               mimetype='application/manifest+json')

@app.route('/sw.js')
def pwa_sw():
    resp = send_from_directory(app.static_folder, 'sw.js',
                               mimetype='application/javascript')
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp
# ─────────────────────────────────────────────────


# --- Groq + HuggingFace keys ---
_GROQ_KEY_Y = os.environ.get('GROQ_API_KEY', '')
_HF_TOKEN_Y = os.environ.get('HUGGINGFACE_TOKEN', '')

@app.route('/api/groq-tarif', methods=['POST'])
def groq_tarif():
    import requests as _req
    data = request.get_json() or {}
    malzemeler = (data.get('malzemeler') or '').strip()
    tercih = (data.get('tercih') or '').strip()
    if not malzemeler and not tercih:
        return jsonify({'success': False, 'error': 'Malzeme veya tercih gerekli'})
    if not _GROQ_KEY_Y:
        return jsonify({'success': False, 'error': 'Groq API key bulunamadi'})
    prompt = f'Elimdeki malzemeler: {malzemeler}\nTercih: {tercih}\n\nBu malzemelere uygun 1 yemek tarifi yaz. Malzemeler, olculer ve adim adim yapilis Turkce olsun.'
    try:
        r = _req.post('https://api.groq.com/openai/v1/chat/completions',
            headers={'Authorization':f'Bearer {_GROQ_KEY_Y}','Content-Type':'application/json'},
            json={'model':'llama-3.3-70b-versatile','messages':[
                {'role':'system','content':'Sen deneyimli bir Turk ascisisin. Pratik ve lezzetli tarifler hazirlarsin.'},
                {'role':'user','content':prompt}
            ],'max_tokens':1200,'temperature':0.7},
            timeout=20)
        if r.ok:
            return jsonify({'success':True,'tarif':r.json()['choices'][0]['message']['content'].strip(),'model':'groq:llama-3.3-70b'})
        return jsonify({'success':False,'error':f'Groq hata: {r.status_code}'})
    except Exception as e:
        return jsonify({'success':False,'error':str(e)})

@app.route('/api/yemek-gorsel', methods=['POST'])
def yemek_gorsel():
    import requests as _req, uuid, os as _os
    data = request.get_json() or {}
    yemek_adi = (data.get('yemek') or '').strip()
    if not yemek_adi:
        return jsonify({'success':False,'error':'Yemek adi gerekli'})
    if not _HF_TOKEN_Y:
        return jsonify({'success':False,'error':'HuggingFace token bulunamadi'})
    prompt = yemek_adi
    if _GROQ_KEY_Y:
        try:
            rg = _req.post('https://api.groq.com/openai/v1/chat/completions',
                headers={'Authorization':f'Bearer {_GROQ_KEY_Y}','Content-Type':'application/json'},
                json={'model':'llama-3.1-8b-instant','messages':[{'role':'user','content':f'Write a short food photography prompt in English for: {yemek_adi}. One line only.'}],'max_tokens':60,'temperature':0.5},
                timeout=8)
            if rg.ok:
                prompt = rg.json()['choices'][0]['message']['content'].strip()
        except Exception:
            pass
    try:
        r = _req.post('https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell',
            headers={'Authorization':f'Bearer {_HF_TOKEN_Y}','Content-Type':'application/json'},
            json={'inputs':prompt},timeout=60)
        if r.status_code==200 and 'image' in r.headers.get('content-type',''):
            static_dir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),'static','generated')
            _os.makedirs(static_dir,exist_ok=True)
            fname = f'yemek_{uuid.uuid4().hex[:10]}.jpg'
            with open(_os.path.join(static_dir,fname),'wb') as _f:
                _f.write(r.content)
            return jsonify({'success':True,'image_url':f'/static/generated/{fname}','prompt':prompt})
        return jsonify({'success':False,'error':f'HuggingFace: {r.status_code}'})
    except Exception as e:
        return jsonify({'success':False,'error':str(e)})

if __name__ == '__main__':
    print("Yemek Tarifleri uygulamasi baslatiliyor...")
    print("Adres: http://localhost:5060")
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5060)), debug=False)
