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


async def generate_questions(source_text, count=3, filename='Study material', exam_override=None, subject_override=None, chapter_override=None):
    key=os.getenv('GROQ_API_KEY','').strip()
    if not key: raise RuntimeError('GROQ_API_KEY missing. Render Environment mein add karo.')
    client=AsyncOpenAI(api_key=key,base_url='https://api.groq.com/openai/v1',timeout=90.0,max_retries=2)
    model=os.getenv('GROQ_MODEL','openai/gpt-oss-120b')
    target_exam = str(exam_override or 'NEET').upper()
    target_subject = str(subject_override or '').strip()
    target_chapter = str(chapter_override or '').strip()
    prompt=f'''You are an expert NEET/JEE question-bank extractor and question writer.

TASK: Read the supplied source carefully and create up to {int(count)} MCQs, aiming to convert EVERY distinct numbered question in the source into exactly one MCQ. Do not stop after the first few questions.
- Preserve the original concept, quantities, units and intent of each source question.
- For descriptive, derivation, numerical or short-answer questions, convert the same learning objective into a clear four-option MCQ.
- For diagram/drawing questions, convert the concept into a text-answerable question; do not claim to have seen a diagram that is not present.
- If source already has options, use them when readable; repair formatting if needed. If options are absent, create four plausible options.
- Do not invent additional unrelated questions just to reach the requested count. Do not silently skip a source question unless it is unreadable or cannot be answered reliably.
- Do NOT reproduce long copyrighted passages verbatim. Keep question wording concise while preserving the tested concept.
- Exactly one answer must be correct. Give a concise explanation and mark uncertain items needs_review=true.
- Use exam '{target_exam}' and subject '{target_subject or 'infer from source'}'. Use chapter '{target_chapter or 'infer from source'}'. These supplied classifications override any conflicting guesses.
- Return JSON only: {{"questions":[{{"exam":"{target_exam}","subject":"{target_subject or 'Physics'}","chapter":"{target_chapter or filename}","question":"...","options":{{"A":"...","B":"...","C":"...","D":"..."}},"answer":"A","explanation":"...","source":"{filename}","needs_review":false}}]}}
SOURCE MATERIAL:
{source_text}'''
    last=None
    for attempt in range(2):
        try:
            response=await client.chat.completions.create(model=model,messages=[{'role':'user','content':prompt}],temperature=0.2,
              max_tokens=int(os.getenv('GROQ_MAX_OUTPUT_TOKENS','6000')),response_format={'type':'json_object'})
            questions = _parse_questions(response.choices[0].message.content or '{}')
            for item in questions:
                if exam_override: item['exam'] = str(exam_override).upper()
                if subject_override: item['subject'] = str(subject_override).title()
                if chapter_override: item['chapter'] = str(chapter_override).strip()
            return questions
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
    
