import os, json, re, asyncio
from openai import AsyncOpenAI


def _parse_questions(raw: str):
    text=(raw or '').strip()
    text=re.sub(r'^```(?:json)?\s*|\s*```$', '', text, flags=re.I)
    parsed=None
    for candidate in (text, text[text.find('{'):text.rfind('}')+1] if '{' in text and '}' in text else ''):
        if not candidate: continue
        try: parsed=json.loads(candidate); break
        except json.JSONDecodeError: pass
    if isinstance(parsed,dict): parsed=parsed.get('questions',parsed.get('items',[]))
    if not isinstance(parsed,list): raise ValueError('AI ne valid JSON return nahi kiya; chunk chhota karke retry karo.')
    clean=[]
    for item in parsed:
        if not isinstance(item,dict): continue
        opts=item.get('options')
        if isinstance(opts,list) and len(opts)==4: opts=dict(zip('ABCD',opts))
        if not isinstance(opts,dict): continue
        opts={str(k).upper().strip():str(v).strip() for k,v in opts.items()}
        ans=str(item.get('answer','')).strip().upper()
        q=str(item.get('question','')).strip()
        if set(opts)!=set('ABCD') or ans not in 'ABCD' or len(ans)!=1 or not q or any(not opts.get(k) for k in 'ABCD'): continue
        exam=str(item.get('exam','NEET')).upper()
        if exam not in ('NEET','JEE'): exam='NEET'
        clean.append({'exam':exam,'subject':str(item.get('subject','General')).title(),'chapter':str(item.get('chapter','')).strip(),
          'question':q,'options':opts,'answer':ans,'explanation':str(item.get('explanation','')).strip(),
          'source':str(item.get('source','AI-generated from study material')).strip(),'year':str(item.get('year','')).strip(),
          'source_type':'ai_generated','needs_review':int(bool(item.get('needs_review',False)))})
    return clean


async def generate_questions(source_text, count=3, filename='Study material'):
    key=os.getenv('GROQ_API_KEY','').strip()
    if not key: raise RuntimeError('GROQ_API_KEY missing. Render Environment mein add karo.')
    client=AsyncOpenAI(api_key=key,base_url='https://api.groq.com/openai/v1',timeout=90.0,max_retries=2)
    model=os.getenv('GROQ_MODEL','openai/gpt-oss-120b')
    prompt=f'''You are an expert NEET/JEE question writer. Read the supplied educational material and create up to {int(count)} ORIGINAL four-option MCQs based on its concepts.
IMPORTANT:
- Do NOT copy long verbatim passages or reproduce a copyrighted book's question bank. Write original questions testing the same concepts.
- If source contains a question but no options, create four plausible options yourself.
- If source is theory/notes/flowchart text, create fresh exam-style questions from it. Do not return an empty list merely because the source has no MCQs.
- Exactly one answer must be correct. Include three plausible but clearly incorrect distractors.
- If the source does not support a confident answer, omit that question or set needs_review=true. Never guess an answer key.
- Classify exam as NEET or JEE and subject as Physics/Chemistry/Botany/Zoology/Mathematics where applicable. Infer chapter from the text; otherwise use the filename.
- Give concise explanation. Return JSON only with shape: {{"questions":[{{"exam":"NEET","subject":"Physics","chapter":"{filename}","question":"...","options":{{"A":"...","B":"...","C":"...","D":"..."}},"answer":"A","explanation":"...","source":"{filename}","needs_review":false}}]}}
SOURCE MATERIAL:
{source_text}'''
    last=None
    for attempt in range(2):
        try:
            response=await client.chat.completions.create(model=model,messages=[{'role':'user','content':prompt}],temperature=0.2,
              max_tokens=int(os.getenv('GROQ_MAX_OUTPUT_TOKENS','1800')),response_format={'type':'json_object'})
            return _parse_questions(response.choices[0].message.content or '{}')
        except Exception as exc:
            last=exc
            if attempt==0: await asyncio.sleep(2)
    raise last


async def ask_ai(prompt, mode='teacher'):
    key=os.getenv('GROQ_API_KEY','').strip()
    if not key: raise RuntimeError('GROQ_API_KEY missing.')
    client=AsyncOpenAI(api_key=key,base_url='https://api.groq.com/openai/v1',timeout=90,max_retries=2)
    model=os.getenv('GROQ_MODEL','openai/gpt-oss-120b')
    system=('You are a careful NEET/JEE tutor. Explain accurately in simple Hinglish unless English is requested. Show steps and admit uncertainty.' if mode=='teacher' else ('Create 8 concise accurate revision flashcards. Use FRONT and BACK labels.' if mode=='flashcards' else 'Create a clear text mind map using nested bullets and arrows. Keep concepts accurate and concise.'))
    r=await client.chat.completions.create(model=model,messages=[{'role':'system','content':system},{'role':'user','content':prompt}],temperature=.25,max_tokens=1500)
    return r.choices[0].message.content or 'Answer nahi mila.'
