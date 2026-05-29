import calendar
import os
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
import requests
import feedparser
from googlenewsdecoder import gnewsdecoder
from bs4 import BeautifulSoup

# 구글 뉴스 한국어 게임 검색 RSS 피드 URL
RSS_URL = "https://news.google.com/rss/search?q=%EA%B2%8C%EC%9E%84&hl=ko&gl=KR&ceid=KR:ko"

def summarize_with_gemini(api_key, title, article_text):
    """
    Gemini 2.5 Flash API를 활용하여 뉴스 본문 텍스트를 핵심 5줄(글머리 기호 형태)로 요약합니다.
    """
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    headers = {"Content-Type": "application/json"}
    
    prompt = (
        f"뉴스 제목: {title}\n"
        f"뉴스 본문:\n{article_text}\n\n"
        "위 뉴스 기사를 자세히 읽고, 가장 중요하고 유용한 핵심 사실 5가지를 뽑아 각각 한 줄씩 총 5줄의 글머리 기호(- ) 형태로 한국어로 요약해줘.\n"
        "말투는 자연스러운 평서문(~다)을 사용하고, 서두에 불필요한 인사말이나 요약 설명('이 기사는', '요약하자면' 등) 없이 곧바로 글머리 기호 목록으로 시작해 줘."
    )
    
    payload = {
        "contents": [{
            "parts": [{
                "text": prompt
            }]
        }],
        "generationConfig": {
            "maxOutputTokens": 2048,
            "temperature": 0.2
        }
    }
    
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=20)
        if response.status_code == 200:
            result = response.json()
            summary = result['candidates'][0]['content']['parts'][0]['text']
            return summary.strip()
        else:
            print(f"Gemini API 오류 (상태 코드: {response.status_code})")
    except Exception as e:
        print(f"Gemini 요약 요청 실패: {e}")
    
    return None

def get_article_summary(google_news_url, title):
    """
    구글 뉴스 리다이렉트 URL을 실제 본문 기사 URL로 디코딩하고,
    Gemini API가 활성화되어 있으면 AI 요약을 적용하고, 그렇지 않거나 에러 발생 시
    페이지의 메타 설명 태그(og:description 또는 description)를 추출하는 폴백(Fallback) 방식을 적용합니다.
    """
    original_url = None
    try:
        decoded = gnewsdecoder(google_news_url)
        if decoded and decoded.get('status') == True:
            original_url = decoded.get('decoded_url')
    except Exception as e:
        print(f"URL 디코딩 실패 ({google_news_url[:50]}...): {e}")
    
    if not original_url:
        original_url = google_news_url
        
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        res = requests.get(original_url, headers=headers, timeout=5)
        res.raise_for_status()
        res.encoding = res.apparent_encoding
        
        soup = BeautifulSoup(res.text, 'html.parser')
        
        # Gemini AI 요약 시도
        api_key = os.environ.get("GEMINI_API_KEY")
        if api_key:
            paragraphs = [p.get_text().strip() for p in soup.find_all('p') if p.get_text().strip()]
            article_text = "\n".join(paragraphs)[:3500]  # 최대 3500자 수집
            
            if len(article_text) > 100:
                print(" -> [Gemini] AI 본문 5줄 요약 중...")
                ai_summary = summarize_with_gemini(api_key, title, article_text)
                if ai_summary:
                    return ai_summary
        
        # 폴백 (HTML 메타 설명 태그 추출)
        print(" -> [Fallback] 메타 태그 요약 추출 중...")
        og_desc = soup.find('meta', property='og:description')
        if og_desc and og_desc.get('content'):
            return og_desc.get('content').strip()
            
        desc = soup.find('meta', attrs={'name': 'description'})
        if desc and desc.get('content'):
            return desc.get('content').strip()
            
    except Exception as e:
        print(f"기사 크롤링 및 요약 중 오류 발생 ({original_url[:50]}...): {e}")
    
    return None

def fetch_latest_news(test_mode=False):
    print("구글 뉴스 피드를 가져오는 중...")
    feed = feedparser.parse(RSS_URL)
    
    if not feed.entries:
        print("뉴스를 가져오지 못했거나 검색 결과가 없습니다.")
        return []
    
    now = datetime.now(timezone.utc)
    time_limit = now - timedelta(hours=24)
    
    filtered_entries = []
    for entry in feed.entries:
        if hasattr(entry, 'published_parsed') and entry.published_parsed:
            epoch_time = calendar.timegm(entry.published_parsed)
            published_dt = datetime.fromtimestamp(epoch_time, tz=timezone.utc)
            if test_mode or published_dt >= time_limit:
                filtered_entries.append((entry, published_dt))
    
    filtered_entries.sort(key=lambda x: x[1], reverse=True)
    
    max_items = 3 if test_mode else 6
    selected_news = filtered_entries[:max_items]
    
    print(f"총 {len(filtered_entries)}개의 최신 뉴스 중 전송 대상 {len(selected_news)}개를 선택했습니다.")
    return selected_news

def clean_title(title):
    parts = title.rsplit(' - ', 1)
    if len(parts) == 2:
        return parts[0], parts[1]
    return title, "구글 뉴스"

def send_to_discord(webhook_url, news_list, test_mode=False):
    if not news_list:
        print("전송할 뉴스가 없습니다.")
        return
    
    embeds = []
    for entry, pub_dt in news_list:
        title, publisher = clean_title(entry.title)
        pub_dt_kst = pub_dt.astimezone(timezone(timedelta(hours=9)))
        time_str = pub_dt_kst.strftime("%Y-%m-%d %H:%M")
        
        print(f"뉴스 처리 중: {title[:35]}...")
        summary = get_article_summary(entry.link, title)
        
        embed = {
            "title": title,
            "url": entry.link,
            "color": 3447003,
            "footer": {
                "text": f"{publisher} | {time_str}"
            }
        }
        
        if summary:
            # 5줄 요약 글을 포함할 수 있도록 최대 제한을 1000자 상향
            if len(summary) > 1000:
                summary = summary[:997] + "..."
            embed["description"] = summary
            
        embeds.append(embed)
    
    title_text = "📢 **[테스트 발송] AI 5줄 요약 최신 게임 뉴스**" if test_mode else "📢 **AI 5줄 요약 최신 게임 뉴스 (오전 8:30 기준)**"
    payload = {
        "content": title_text,
        "embeds": embeds
    }
    
    try:
        response = requests.post(webhook_url, json=payload)
        if response.status_code == 204:
            print("디스코드 메시지 전송 성공!")
        else:
            print(f"디스코드 메시지 전송 실패 (상태 코드: {response.status_code})")
            print(response.text)
    except Exception as e:
        print(f"디스코드 전송 중 에러 발생: {e}")

def main():
    test_mode = "--test" in sys.argv
    
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not webhook_url:
        print("에러: DISCORD_WEBHOOK_URL 환경 변수가 설정되지 않았습니다.")
        if not test_mode:
            sys.exit(1)
        else:
            print("[테스트 모드 경고] 환경 변수가 없어 실제 발송은 생략하고 터미널에 뉴스를 출력합니다.")
    
    news_list = fetch_latest_news(test_mode)
    
    if test_mode and not webhook_url:
        print("\n=== [테스트 모드 뉴스 목록 및 AI 요약] ===")
        for entry, pub_dt in news_list:
            title, publisher = clean_title(entry.title)
            summary = get_article_summary(entry.link, title)
            print(f"- 제목: {title}")
            print(f"  출처: {publisher}")
            print(f"  시간: {pub_dt.astimezone(timezone(timedelta(hours=9))).strftime('%Y-%m-%d %H:%M')}")
            print(f"  요약:\n{summary if summary else '요약 실패'}")
            print(f"  링크: {entry.link}\n")
    else:
        send_to_discord(webhook_url, news_list, test_mode)

if __name__ == "__main__":
    main()
