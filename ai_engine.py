import os, json, re
from openai import AsyncOpenAI

async def generate_questions(source_text, count=40):
    key = os.getenv('GROQ_API_KEY', '').strip()
    if not key:
        raise RuntimeError('GROQ_API_KEY missing. Add it in Render Environment to enable PDF question extraction.')
    client = AsyncOpenAI(api_key=key, base_url='https://api.groq.com/openai/v1')
    model = os.getenv('GROQ_MODEL', 'openai/gpt-oss-120b')
    prompt = f"""Extract only complete existing MCQs from this educational text. Do not invent or paraphrase questions. Return a JSON array. Each item must contain exam (NEET or JEE), subject, chapter, question, options object A-D, answer A-D, explanation, source. Skip incomplete MCQs.
Return at most approximately {count} questions.
SOURCE TEXT:\n{source_text}"""
    response = await client.chat.completions.create(model=model, messages=[{'role':'user','content':prompt}], temperature=0.0, max_tokens=int(os.getenv('GROQ_MAX_OUTPUT_TOKENS', '2200')))
    content = response.choices[0].message.content or '[]'
    content = re.sub(r'^```(?:json)?\s*|\s*```$', '', content.strip(), flags=re.I)
    data = json.loads(content)
    if not isinstance(data, list): raise ValueError('AI response was not a JSON list')
    return data
