import os, json, re
from openai import AsyncOpenAI

async def generate_questions(source_text, count=40):
    """Extract MCQs that already exist in the uploaded source text.

    Do not invent replacement questions: preserving the source question and
    its options is the primary requirement. If the chunk contains no complete
    MCQs, return an empty list.
    """
    key = os.getenv('GROQ_API_KEY', '').strip()
    if not key:
        raise RuntimeError('GROQ_API_KEY missing. Add it in Render Environment to enable PDF question extraction.')
    client = AsyncOpenAI(api_key=key, base_url='https://api.groq.com/openai/v1')
    model = os.getenv('GROQ_MODEL', 'openai/gpt-oss-120b')
    prompt = f'''You are extracting an existing exam question bank from supplied educational text.
Return EVERY complete multiple-choice question (MCQ) that appears in the text. Do not create new questions, do not paraphrase the question, and do not replace it with a similar question. Preserve the original question wording and all four options as closely as possible.

For each extracted question return these keys: exam (NEET or JEE), subject (Physics/Chemistry/Botany/Zoology/Mathematics), chapter, question, options (object with exactly A,B,C,D), answer (A/B/C/D), explanation, source.
If the answer key is present, use it. If no answer is shown, solve the question and provide the most defensible answer; put a short explanation. Ignore incomplete questions that do not have four identifiable options. Do not invent missing options. If no complete MCQs appear, return an empty JSON array.
The number {count} is only a rough output target, NOT a hard limit: include all complete MCQs in this text.
Return ONLY a valid JSON array, without Markdown fences or commentary.

SOURCE TEXT:
{source_text}'''
    response = await client.chat.completions.create(
        model=model,
        messages=[{'role': 'user', 'content': prompt}],
        temperature=0.0,
        max_completion_tokens=16000,
    )
    content = response.choices[0].message.content or ''
    content = re.sub(r'^```(?:json)?\s*|\s*```$', '', content.strip(), flags=re.I)
    data = json.loads(content)
    if not isinstance(data, list):
        raise ValueError('AI response was not a JSON list')
    return data
    
