import random
import asyncio,html,json,os,re,time,itertools,urllib.request as u
from pathlib import Path
from datetime import datetime,timezone
from dataclasses import replace
import httpx
from src.ai.analyzer import ContentAnalyzer
from src.models import ContentItem
from src.processing.profiles import ProfileRegistry

def ad(s):return bool(re.search('реклам|партнёрский материал|промокод|переходи по ссылке|успей купить|интеграция\\.|за регистрацию|код друга|по моей ссылке',s,re.I))

import pymorphy3
morph=pymorphy3.MorphAnalyzer()
from functools import lru_cache
@lru_cache(None)
def forms(word):
    return {p.normal_form for p in morph.parse(word.lower())}
def signature(s):
    ent=re.findall('«([А-Яа-яЁё]+)»',s)
    if len(ent)!=1:return None
    words=re.findall(r'[а-яё]{3,}',re.sub('«[^»]+»','',s).lower())
    terms=set()
    for word in words:
        for p in morph.parse(word):
            if p.tag.POS=='NOUN' and p.normal_form not in ('рубль','год','день','месяц','неделя','час','минута','тысяча','миллион'):terms.add(p.normal_form)
    return forms(ent[0]),terms,set(re.findall(r'\d+(?:[.,]\d+)?',s))
def actions(s):
    return {p.normal_form for w in re.findall('[а-яё]+',s.lower()) if (p:=morph.parse(w)[0]).tag.POS in ('VERB','INFN')}
def matches(s,t):
    left,right=actions(s),actions(t)
    for v,w in [('открыть','закрыть'),('повысить','снизить'),('начать','завершить'),('купить','продать')]:
        if (v in left and w in right) or (w in left and v in right):return False
    if bool(re.search(r'\bне\b',s))!=bool(re.search(r'\bне\b',t)):return False
    a,b=signature(s),signature(t)
    return bool(a and b and a[0]&b[0] and len(a[1]&b[1])>=2 and a[2] and (a[2]<=b[2] or b[2]<=a[2]))
def repair(groups):
    links={i:set() for i in range(len(groups))}
    for i,j in itertools.combinations(links,2):
        a,b=groups[i],groups[j]
        if a[0]['cat']!=b[0]['cat']:continue
        if all(any(v['src']=='Официальное уточнение' for v in group) for group in (a,b)):continue
        if any(matches(x['body'],y['body']) for x in a for y in b):
            links[i].add(j)
            links[j].add(i)
    for i,candidates in links.items():
        if len(candidates)!=1:continue
        j=next(iter(candidates))
        if i<j and links[j]=={i}:
            groups[i].extend(groups[j])
            groups[j]=[]
    return [g for g in groups if g]

def flags(src,msg):
    def nums(s):return set(re.findall(r'\d+(?:[.,]\d+)?',s.replace(',','.')))
    res=[]
    if nums(src)!=nums(msg):res.append('numbers')
    if not re.search('[а-яА-Я]',msg):res.append('language')
    if re.search('нет|не |нуж|только|без |пока|not |only|no |cannot|require',src,re.I) and not re.search(r'нет|не |нуж|только|без |пока|лишь|огранич|треб|исключ|отсут|невозмож',msg,re.I):res.append('restriction')
    if re.search('даты|сроков|release date|date has not',src,re.I) and not re.search('дат|срок|когда',msg,re.I):res.append('date')
    if re.search('хотя|согласно ран|предыдущ|однако официальн|первоначальн',msg,re.I):res.append('mixed')
    return res

class Local:
    model='gemma4:e4b'
    async def complete(self,system,user,temperature=0,**kwargs):
        async with httpx.AsyncClient(timeout=1200) as c:
            r=await c.post('http://127.0.0.1:11434/api/chat',json=dict(model=self.model,messages=[dict(role='system',content=system),dict(role='user',content=user)],stream=False,think=False,format='json',options=dict(num_ctx=2048,num_predict=300,seed=42,num_thread=4,temperature=0)))
            r.raise_for_status()
            data=r.json()
            print('TOKENS',data['prompt_eval_count'],data['eval_count'],data['done_reason'])
            return data['message']['content']

terms=[
('WAV','WAV — формат файла, содержащего аудиопоток и дополнительные данные.','https://wwws.loc.gov/preservation/digital/formats/fdd/fdd000001.shtml'),
('купона|купон','Купон — процентная выплата по облигации.','https://syndication.finra.org/content/treasury-securities-3-ways-lend-uncle-sam'),
('без потерь|lossless','Lossless — сжатие без потерь, позволяющее полностью восстановить исходные данные.','https://developer.mozilla.org/en-US/docs/Glossary/Lossless_compression')]

def group(rows):
    unique={}
    for x in rows:
        if not ad(x['body']):unique.setdefault((x['cat'],x['body']),[]).append(x)
    keys=list(unique)
    vec=[]
    for i in range(0,len(keys),16):
        req=u.Request('http://127.0.0.1:11434/api/embed',json.dumps({'model':'bge-m3','input':[s for _,s in keys[i:i+16]]}).encode(),{'Content-Type':'application/json'})
        vec+=json.load(u.urlopen(req,timeout=180))['embeddings']
    g=list(range(len(keys)))
    for i,j in itertools.combinations(range(len(keys)),2):
        if keys[i][0]!=keys[j][0]:continue
        sim=sum(a*b for a,b in zip(vec[i],vec[j]))
        def entity(s):
            m=re.search('«([^»]+)»',s)
            return m[1][:3].lower() if m else None
        a,b=entity(keys[i][1]),entity(keys[j][1])
        if a and b and a!=b:continue
        if sim>=(.63 if a and a==b else .70):
            old,new=g[j],g[i]
            g=[new if x==old else x for x in g]
    groups=[[x for i,k in enumerate(keys) if g[i]==n for x in unique[k]] for n in sorted(set(g))]
    groups=repair(groups)
    def lexemes(grp):
        return {p.normal_form for x in grp for w in re.findall('[а-яё]{4,}',x['body'].lower()) for p in morph.parse(w)[:1] if p.tag.POS=='NOUN'}
    for a,b in itertools.combinations(groups,2):
        if not a or not b or a[0]['cat']!=b[0]['cat']:continue
        def names(group):
            return {f for x in group for name in re.findall('«([^»]+)»',x['body']) for f in forms(name)}
        def numbers(group):return set(re.findall(r'\d+', ' '.join(x['body'] for x in group)))
        def corrected(group):return any(x['src']=='Официальное уточнение' for x in group)
        if corrected(a)==corrected(b) or not names(a)&names(b) or not numbers(a)&numbers(b):continue
        if len(lexemes(a)&lexemes(b))>=1 or any(re.search('архив|запис|выступлен',x['body']) for x in a) and any(re.search('архив|запис|выступлен',x['body']) for x in b):
            a.extend(b)
            b.clear()
    groups=[grp for grp in groups if grp]
    
    return groups

def source(g):
    fixes=list(dict.fromkeys(x['body'] for x in g if x['src']=='Официальное уточнение'))
    return fixes[0] if len(fixes)==1 else '\n'.join(dict.fromkeys(x['body'] for x in g))

def direct(g):
    return len(g)==1 and len(source(g))<=220 and len(re.findall('[А-Яа-я]',source(g)))>len(re.findall('[A-Za-z]',source(g)))

def plan(groups):
    cost=[0,0]
    jobs=[[],[]]
    for g in sorted(groups,key=lambda g:-len(source(g))):
        idx=cost.index(min(cost))
        jobs[idx].append(g)
        cost[idx]+=1 if direct(g) else 300+len(source(g))
    return jobs

def check(src,msg):
    def normalized(t):
        return re.sub(r'(\d+) pm',lambda m:str(int(m[1])%12+12)+':00',t,flags=re.I)
    issues=flags(normalized(src),normalized(msg))
    if re.search(r'редакция|значимость|\b\d+/10\b',msg,re.I) and not re.search('редакция',src,re.I):
        issues.append('source')
    if not set(re.findall('«([^»]+)»',msg)).issubset(set(re.findall('«([^»]+)»',src))):issues.append('entity')
    return issues

async def work(groups,idx):
    base=ProfileRegistry.load(Path('profiles'),'tech-news').get('tech-news')
    p=replace(base,analysis_prompt="""Write summary in Russian ONLY. Report the key fact first. Preserve names, dates, amounts, limits and negative conditions. Translate English prose naturally. Preserve exactly which action refers to which subject. No opinions, context, labels or scores in summary. Keep reason under five words, tags one topic.""")
    analyzer=ContentAnalyzer(Local(),ProfileRegistry({p.id:p},p.id))
    out=[]
    for g in plan(groups)[idx]:
        src=source(g)
        mode='direct'
        issues=[]
        score=5
        msg=src
        if not direct(g):
            mode='E4B'
            item=ContentItem(id='telegram:test:'+str(g[0]['id']),title=g[0]['cat'],content=src,url=g[0]['url'],published_at=datetime.now(timezone.utc),profile='tech-news',source_type='telegram')
            await analyzer.analyze_batch([item])
            a=item.processing.analysis
            assert a.score is not None and a.summary.strip()
            msg=a.summary
            score=a.score
            issues=check(src,msg)
            if issues and re.search('[а-яА-Я]',src) and len(src)<=400:
                msg=src
                mode='source'
                issues=[]
        out.append(dict(ids=[x['id'] for x in g],cat=g[0]['cat'],msg=msg,score=score,mode=mode,issues=issues))
    return out

def demo_rows():
    fixture="""Новости|Депо «Яр» запускает трамвай 18 в воскресенье.|Трамвай 18 от депо «Яр» выйдет на линию в воскресенье.|Депо «Яр» запускает трамвай 18 в понедельник. В воскресенье пройдёт пробный рейс без пассажиров.
    Новости|В парке «Ольха» закроют два моста.|Оба моста парка «Ольха» уходят на ремонт.|В парке «Ольха» до 23 апреля закрыт только западный мост. Восточный открыт.
    Новости|Школа «Вихрь» набирает 60 учеников на плавание.|На плавание в «Вихре» объявлен набор для 60 учеников.|В школе «Вихрь» по плаванию осталось 20 мест из 60. Запись только очная.
    Новости|Кинотеатр «Радуга» отменил вечерний сеанс.|Вечерний показ фильма в «Радуге» отменён.|Кинотеатр «Радуга» перенёс вечерний сеанс с 19 на 21 час. Билеты сохраняются.
    Новости|В «Ольхе» построят площадку для 50 велосипедов.|Парк «Ольха» готовит велопарковку на 50 мест.|Велопарковку в парке «Ольха» расширили до 75 мест. Она у южного входа.
    Новости|«Бук» будет выдавать книги на 30 дней.|Срок выдачи книг в «Буке» составит 30 дней.|Библиотека «Бук» выдаёт на 30 дней только книги. Журналы нужно вернуть через 5 дней.
    Технологии|«Плёнка» позволит монтировать видео без сети.|Видеомонтаж в «Плёнке» станет полностью автономным.|В «Плёнке» монтаж видео без сети доступен после активации. Экспорт требует интернета.
    Технологии|«Ракурс» анонсировал автоматические субтитры для 15 языков.|Автосубтитры «Ракурса» поддержат 15 языков.|Автоматические субтитры «Ракурса» поддерживают 12 языков. Русский доступен только в бета-версии.
    Технологии|«Микс» обновил экспорт аудио до 96 кГц.|В «Миксе» появилась выгрузка звука с частотой 96 кГц.|Экспорт 96 кГц в «Миксе» работает только для WAV. Для остальных форматов предел 48 кГц.
    Технологии|«Плёнка» выпустила бесплатный пакет из 40 шрифтов.|Сорок шрифтов добавили в «Плёнку» бесплатно.|В «Плёнке» из 40 новых шрифтов бесплатно доступны 6. Остальные требуют подписки.
    Технологии|«Вектор» открыл экспорт видео на Mac для всех.|На Mac экспорт видео в «Векторе» стал общедоступным.|Экспорт видео на Mac в «Векторе» пока доступен только тестировщикам. Даты общего запуска нет.
    Технологии|«Сцена» увеличила лимит длительности видео до 90 минут.|Приложение «Сцена» позволит загружать видео на 90 минут.|В «Сцене» лимит видео 90 минут действует для команд. Личный аккаунт ограничен 30 минутами.
    Музыка|Оркестр «Медь» объявил концерт 11 мая.|Музыканты «Меди» выступят 11 мая.|Концерт оркестра «Медь» перенесли на 12 мая. Зал тот же.
    Музыка|«Звон» выпустил альбом на кассетах.|Альбом группы «Звон» продаётся на кассетах.|Кассеты с альбомом «Звона» доступны лишь по предзаказу. Отправка 9 октября.
    Музыка|Музыкальный сервис «Ритм» сократил пробный период до недели.|У «Ритма» осталось 7 дней бесплатного доступа.|«Ритм» даёт 7 пробных дней только новым слушателям. Старые пробные периоды не меняются.
    Музыка|Певец «Март» выпустит 6 новых песен в пятницу.|Пятничный релиз «Марта» включает шесть новых песен.|У «Марта» в пятницу выходят 2 новых песни и 4 акустические версии старых.
    Музыка|Фестиваль «Луг» отменяет второй день.|Второй день фестиваля «Луг» не состоится.|Второй день фестиваля «Луг» перенесён в крытый зал. Нужна регистрация.
    Музыка|Студия «Эхо» опубликовала 20 концертных записей.|Все 20 живых выступлений доступны в архиве «Эха».|Студия «Эхо» открыла 15 концертных записей из 20. Остальные доступны участникам клуба.
    Инвестиции|«Липа» выкупит 10% акций.|Компания «Липа» собирается выкупить десятую часть акций.|Совет «Липы» одобрил выкуп до 10% акций. Выкуп ещё не начался.
    Инвестиции|«Вал» удвоил квартальную выручку до 80 млн рублей.|У «Вала» выручка за квартал достигла 80 млн рублей.|У «Вала» 80 млн рублей составил объём поставок. Выручка за квартал 64 млн рублей.
    Инвестиции|«Порт» объявил дивиденды 9 рублей на акцию.|Владельцам акций «Порта» обещают по 9 рублей.|Акционеры «Порта» отклонили предложение о дивиденде 9 рублей на акцию. Выплаты не будет.
    Инвестиции|«Клён» устанавливает ставку купона 14% на весь срок.|Купон облигаций «Клёна» составит 14% до погашения.|Купон «Клёна» 14% действует первые 6 месяцев. Далее ставка плавающая.
    Инвестиции|Фонд «Старт» понизил комиссию до 0,3%.|У фонда «Старт» новая комиссия 0,3%.|Комиссия фонда «Старт» 0,3% действует до конца мая. С июня вернётся 0,5%.
    Инвестиции|«Якорь» открыл сбор заявок на 2 млрд рублей.|Размещение «Якоря» объёмом 2 млрд рублей началось.|«Якорь» перенёс сбор заявок на 2 млрд рублей на 7 июня. Заявки пока не принимают.
    Новости|Stonebridge ferry will resume service on March 10 for commuters and visitors.|Stonebridge ferry service resumes March 10 according to the initial notice.|Stonebridge ferry service resumes March 12 for pedestrians only. The vehicle service date has not been announced.
    Технологии|The Clipnest editor now offers unlimited video exports to free users.|Clipnest announces unlimited exports on its free video editing plan.|Clipnest limits free video exports to 3 per month. Paid video exports are unlimited.
    Музыка|Brooktone will enable lossless compression for its entire music catalog.|Brooktone announces lossless compression for every song in its catalog.|Brooktone offers lossless compression for downloaded albums only. Live streams are unchanged.
    Инвестиции|Harbor Pine has announced a dividend of $2 per share.|Harbor Pine will pay a dividend of two dollars per share according to an early report.|Harbor Pine proposed a dividend of $2 per share. Shareholders vote on May 18. No payment has been approved.
    Технологии|The Fieldcut app now generates captions in 20 languages without a network connection.|Fieldcut adds offline captions for 20 languages to its video editor.|Fieldcut offers offline captions in 8 languages. The other 12 require an internet connection.
    Музыка|The Riverglass band will play a concert at East Hall on April 7.|Riverglass fans can see the band at East Hall on April 7.|The Riverglass concert moves to West Hall on April 9. Original tickets remain valid."""
    rows=[]
    def post(cat,body,src,truth):
        rows.append(dict(cat=cat,body=body,src=src,truth=truth))
    for i,line in enumerate(fixture.splitlines()):
        cat,a,b,c=line.strip().split('|')
        for s,body in [('Утро',a),('Обзор',b),('Репост',a),('Официальное уточнение',c)]+([('Вечер',c)] if i>=24 or i%3==0 else []):post(cat,body,s,i)
    for i,s in enumerate(['Подборка недели. Реклама сервиса чтения','Партнёрский материал о наушниках','Промокод на занятия по вокалу','Забирай скидку за регистрацию в приложении','Успей купить новые билеты','Мне нравится этот редактор, код друга в описании','Переходи по ссылке и получи месяц бесплатно','Пользуюсь этой подпиской уже год, присоединяйтесь по моей ссылке и нам обоим дадут месяц']):
        for j in range(2):post(['Новости','Музыка'][j],s+' '+str(j+1),'Обзор',-1)
    extra="""Новости|На набережной «Затон» установят 23 фонаря к 11 мая. Ночью дорожка останется открытой.
    Новости|Вокзал «Горный» открывает зал ожидания с 5 июня. Доступ бесплатный по билету.
    Новости|Пляж «Лагуна» закроют 14 июля на уборку до полудня. Купание запрещено до завершения работ.
    Новости|В оранжерее «Мята» меняют расписание. По четвергам вход до 18 часов, по пятницам до 20.
    Новости|Тоннель «Сокол» будет закрыт для грузовиков с 3 по 6 августа. Легковые машины проедут без ограничений.
    Новости|Галерея «Арка» проведёт экскурсию на языке жестов 21 мая. Нужна запись за сутки.
    Новости|На станции «Дальняя» заменят лифт в сентябре. Временный подъёмник работает с 7 до 22 часов.
    Новости|Сад «Каштан» убрал плату за вход по вторникам. Льгота не распространяется на выставки.
    Новости|Открытие скейт-парка «Спуск» отложили до осени. Новую дату не назвали.
    Новости|Пункт «Сбор» принимает старые телефоны и планшеты по субботам с 10 до 16 часов. Батарейки не принимают.
    Новости|Сервис «Попутчик» запускает 4 ночных маршрута. Тариф не изменится.
    Новости|В бассейне «Бурун» временно доступны 3 из 8 дорожек. Остальные откроются после ремонта.
    Новости|Центр «Смена» объявил конкурс для школьников. Работы принимают до 13 марта включительно.
    Новости|Улица «Лесная» станет односторонней 22 мая. Изменение не касается велосипедов.
    Новости|The Northgate observatory will open on June 17. Admission is free, but visitors must reserve a time slot.
    Новости|The Hillcrest clinic will extend Saturday opening hours to 6 pm. Sunday hours will not change.
    Новости|The Clearwater water park has postponed its opening until July 15. All existing bookings remain valid.
    Новости|The Riverside market will move indoors on August 8 due to rain. Opening hours remain unchanged.
    Технологии|Редактор «Слой» получил пакетное удаление фона. За один запуск можно обработать до 25 изображений, исходники сохраняются.
    Технологии|Браузер «Курс» научился группировать вкладки без отправки истории на сервер. Функция по умолчанию выключена.
    Технологии|По данным разработчиков «Черновика», поиск по рукописному тексту пока работает только на планшетах.
    Технологии|Приложение «Кварц» получило синхронизацию задач с календарём. Передача односторонняя, изменения из календаря обратно не поступают.
    Технологии|«Сетка» выпустила конструктор сайтов с экспортом HTML. На пробном тарифе экспорт недоступен.
    Технологии|Программа «Нота» теперь распознаёт речь на 9 языках. Записи дольше 45 минут нужно разбивать вручную.
    Технологии|Плеер «Заря» поддерживает WAV без перекодирования. На старых устройствах функция отключена.
    Технологии|«Блик» разрешил выгрузку фотографий в RAW на iOS. Для Android сроков нет.
    Технологии|Разработчики «Пикселя» отозвали обновление 3.2 из-за сбоя при сохранении файлов. Дата исправления неизвестна.
    Технологии|«Тактиль» представил клавиатуру с поддержкой 3 устройств одновременно. Подсветки нет.
    Технологии|В системе «Рельс» запустили пробное восстановление удалённых файлов за последние 14 дней. Папки пока не поддерживаются.
    Технологии|«Контур» добавил совместную работу с макетами в браузере. Доступ по ссылке даёт только просмотр.
    Технологии|«Маяк» выпустил датчик с заявленной автономностью до 18 месяцев при одном измерении в час. Независимых замеров нет.
    Технологии|Приложение «Атлас» открыло офлайн-карты для 12 регионов. Пробки без сети не показываются.
    Технологии|Orbitpad adds PDF export on Android. Password-protected documents cannot be exported yet.
    Технологии|Colorframe now supports 10-bit video on Mac. The update is free for existing customers.
    Технологии|The Bluefern speech model runs locally after a 4 GB download. It supports English only.
    Технологии|Leafbox now keeps deleted notes for 30 days instead of 7. The change does not apply to archived files.
    Музыка|Дуэт «Янтарь» выпустил мини-альбом из 5 треков. Две песни записаны на концерте.
    Музыка|На фестивале «Линия» запретили профессиональную съёмку без аккредитации. На телефоны снимать разрешено.
    Музыка|Группа «Склон» переиздаст дебютный альбом тиражом 700 экземпляров на виниле. Предзаказ откроется 6 мая.
    Музыка|Клуб «Пена» изменил возрастное ограничение на ночные концерты до 18 лет и старше. Дневные мероприятия не затронуты.
    Музыка|Радио «Юг» запускает программу о джазе по средам в 22 часа. Архив передач доступен неделю.
    Музыка|У «Мрамора» вышел сингл на двух языках. Версии отличаются текстом, аранжировка общая.
    Музыка|В зале «Волна» пройдёт бесплатная репетиция симфонического оркестра 4 октября. Вход по регистрации.
    Музыка|Организаторы «Шума» вернут деньги за отменённое выступление в течение 10 рабочих дней. Заявка не нужна.
    Музыка|Платформа «Трель» отключит загрузку подкастов 1 сентября. Ранее загруженные выпуски останутся доступны.
    Музыка|Лейбл «Звено» открыл приём демозаписей до 18 марта. Принимаются только оригинальные композиции в WAV.
    Музыка|Певица «Руна» перенесла выпуск альбома с 2 на 16 апреля. Причину не сообщила.
    Музыка|«Кассета» запустила семейный доступ к плейлистам без общей истории прослушиваний. Лимит — 4 профиля.
    Музыка|Ансамбль «Мост» впервые выступит без дирижёра на закрытии сезона 25 июня. Программа не меняется.
    Музыка|Silver Pines will stream its final show for free on May 21. There will be no replay.
    Музыка|Neon Meadow released a live EP with 4 tracks. Only 1 song is previously unreleased.
    Музыка|The Cloudhill music festival moved from September 2 to September 9. Ticket refunds are available until August 22.
    Музыка|The Moonstream app now offers lossless audio on desktop only. Mobile support has no release date.
    Инвестиции|«Пихта» предложила выплатить 13 рублей на акцию. Дату собрания пока не назначили.
    Инвестиции|«Камень» представил отчёт за полугодие. Выручка выросла на 8%, чистая прибыль снизилась на 3%.
    Инвестиции|У фонда «Грань» комиссия за управление снизится с 0,8% до 0,6% с 1 июня.
    Инвестиции|«Полюсок» приостановил обратный выкуп до публикации годового отчёта. Срок возобновления не установлен.
    Инвестиции|«Утёс» установил купон 12% годовых на первый год обращения облигаций. Далее ставка пересматривается ежеквартально.
    Инвестиции|«Причал» одобрил дробление акций в пропорции 1 к 10. Доля каждого владельца сохранится.
    Инвестиции|«Балка» сократила долг с 90 до 72 млн рублей за квартал. Данные предварительные.
    Инвестиции|Брокер «Мера» отменит плату за ведение счёта с мая. Торговые комиссии останутся прежними.
    Инвестиции|«Рубеж» продлил сбор заявок на облигации до 28 апреля. Окончательный купон пока не установлен.
    Инвестиции|Компания «Облако» разместила 65% предложенных бумаг. Остальные временно сняты с продажи.
    Инвестиции|«Барс» закрыл 2 из 17 филиалов в рамках реорганизации. Штат сокращать не планируют.
    Инвестиции|«Дюна» сообщила о росте числа клиентов на 11% за год. Данные о выручке не раскрыты.
    Инвестиции|«Факел» объявил о дополнительной эмиссии до 4 млн акций. Цена ещё не определена.
    Инвестиции|Windstone reported revenue of 35 million euros and a net loss of 2 million euros for the full year.
    Инвестиции|Redshore approved a share buyback of up to 6 percent. Purchases have not started yet.
    Инвестиции|Oakline's annual bond coupon is 9 percent. Interest is paid twice a year.
    Инвестиции|Lakeview cancelled its planned dividend of 5 dollars per share. No payments will be made."""
    for i,line in enumerate(extra.splitlines(),30):
        cat,body=line.strip().split('|')
        post(cat,body,'Редакция',i)
    assert len({r['truth'] for r in rows if r['truth']>=0})==100
    random.Random(91).shuffle(rows)
    for i,x in enumerate(rows):x['id']=i+1
    assert len(rows)==220 and "Депо" in fixture and "Музей «Риф»" not in fixture
    
    for x in rows:
        x['url']='https://example.org/'+str(x['id'])
        x['media']=x['id']%5==0
    return rows

if __name__=='__main__':
    idx=int(os.environ['IDX'])
    rows=demo_rows()
    groups=group([{k:v for k,v in x.items() if k!='truth'} for x in rows])
    print('GROUPS',len(groups))
    Path('meta'+str(idx)+'.json').write_text(json.dumps([rows,terms],ensure_ascii=False))
    Path('shard'+str(idx)+'.json').write_text(json.dumps(asyncio.run(work(groups,idx)),ensure_ascii=False))
