import os, json, re
from openai import AsyncOpenAI

async def generate_questions(source_text, count=10):
    key = os.getenv('GROQ_API_KEY', '').strip()
    if not key:
        raise RuntimeError('GROQ_API_KEY missing. Add it in Render Environment to enable PDF-to-quiz generation.')
    client = AsyncOpenAI(api_key=key, base_url='https://api.groq.com/openai/v1')
    model = os.getenv('GROQ_MODEL', 'openai/gpt-oss-120b')
    prompt = f'''Create up to {count} original practice MCQs based ONLY on the supplied educational text. Do not reproduce long passages. Return ONLY a JSON array. Each item must have keys exam (NEET or JEE), subject (Physics/Chemistry/Botany/Zoology/Mathematics), chapter, question, options (object with A,B,C,D), answer (A/B/C/D), explanation, source. Make exactly one correct answer and plausible distractors. Do not invent facts absent from the text. If the source subject/exam cannot be determined, use NEET and the closest subject.\nSOURCE TEXT:\n{source_text}'''
    response = await client.chat.completions.create(model=model, messages=[{'role':'user','content':prompt}], temperature=0.2)
    content = response.choices[0].message.content or ''
    content = re.sub(r'^```(?:json)?\s*|\s*```$', '', content.strip(), flags=re.I)
    data = json.loads(content)
    if not isinstance(data, list): raise ValueError('AI response was not a JSON list')
    return data
