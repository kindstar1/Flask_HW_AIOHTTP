import json
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)

from aiohttp import web
from aiohttp_session import setup, get_session
from aiohttp_session.cookie_storage import EncryptedCookieStorage
from werkzeug.security import generate_password_hash, check_password_hash
from db_async import Session, User, Ad, init_db
from sqlalchemy import select
from sqlalchemy.orm import selectinload

_secret = os.getenv("SECRET_KEY")
if not _secret:
    raise RuntimeError("Добавьте SECRET_KEY в .env")

app = web.Application()
setup(app, EncryptedCookieStorage(_secret.strip()))


async def _on_startup(app: web.Application) -> None:
    await init_db()


app.on_startup.append(_on_startup)


def _ad_id_from_request(request: web.Request) -> int | None:
    try:
        return int(request.match_info["id"])
    except (KeyError, ValueError, TypeError):
        return None


async def create_ad(request):
    aiohttp_session = await get_session(request)
    if "user_id" not in aiohttp_session:
        return web.json_response({"error": "unauthorized"}, status=401)
    try:
        user_id = int(aiohttp_session["user_id"])
    except (TypeError, ValueError):
        return web.json_response({"error": "invalid session"}, status=401)

    try:
        data = await request.json()
    except ValueError:
        return web.json_response({"error": "Invalid JSON data"}, status=400)
    except Exception:
        return web.json_response({"error": "JSON data required"}, status=400)

    title = data.get('title')
    if title is None:
        return web.json_response({"error": "title is required"}, status=400)

    description = data.get('description', '')
    
    ad = Ad(title=title, description=description, user_id=user_id)
    
    try:
        async with Session() as db_session:
            db_session.add(ad)
            await db_session.commit()
            res = await db_session.execute(
                select(Ad).where(Ad.id == ad.id).options(selectinload(Ad.user))
            )
            ad = res.scalar_one()
            return web.json_response(ad.to_dict(), status=201)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

app.router.add_post('/ads', create_ad)


async def get_ads(request):
    async with Session() as db_session:
        result = await db_session.execute(
            select(Ad).options(selectinload(Ad.user)).order_by(Ad.id)
        )
        ads = result.scalars().all()
        return web.json_response([ad.to_dict() for ad in ads], status=200)

app.router.add_get('/ads', get_ads)


async def get_ad(request):
    ad_id = _ad_id_from_request(request)
    if ad_id is None:
        return web.json_response({"error": "invalid ad id"}, status=400)

    async with Session() as db_session:
        result = await db_session.execute(
            select(Ad).where(Ad.id == ad_id).options(selectinload(Ad.user))
        )
        ad = result.scalar_one_or_none()
        if ad is None:
            return web.json_response({"error": "not found"}, status=404)
        return web.json_response(ad.to_dict(), status=200)

app.router.add_get('/ads/{id}', get_ad)


async def delete_ad(request):
    
    aiohttp_session = await get_session(request)
    if "user_id" not in aiohttp_session:
        return web.json_response({"error": "Unauthorized"}, status=401)
    try:
        session_user_id = int(aiohttp_session["user_id"])
    except (TypeError, ValueError):
        return web.json_response({"error": "invalid session"}, status=401)

    ad_id = _ad_id_from_request(request)
    if ad_id is None:
        return web.json_response({"error": "invalid ad id"}, status=400)

    async with Session() as db_session:
        ad = await db_session.get(Ad, ad_id)
        if ad is None:
            return web.json_response({"error": "not found"}, status=404)
        if ad.user_id != session_user_id:
            return web.json_response(
                {
                    "error": "forbidden",
                    "detail": "Удалить может только автор объявления (войдите тем же пользователем, что создал объявление).",
                },
                status=403,
            )
        await db_session.delete(ad)
        await db_session.commit()
        return web.json_response({"message": "ad deleted"}, status=200)

app.router.add_delete('/ads/{id}', delete_ad)

async def create_user(request):
    
    try:
        data = await request.json()
    except ValueError as e:
        return web.json_response({"error": "Invalid JSON data"}, status=400)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=400)
    
    if not data.get('name'):
        return web.json_response({"error": "name is required"}, status=400)
    if not data.get('email'):
        return web.json_response({"error": "email is required"}, status=400)
    if not data.get('password'):
        return web.json_response({"error": "password is required"}, status=400)
    
    name = data.get('name')
    email = data.get('email')
    password = data.get('password')

    user = User(name=name, email=email, password_hash=generate_password_hash(password))
    
    try:
        async with Session() as db_session:
            result = await db_session.execute(select(User).where(User.email == email))
            existing_user = result.scalar_one_or_none()
            if existing_user:
                return web.json_response({"error": "user already exists"}, status=400)
            
            db_session.add(user)
            await db_session.commit()
            await db_session.refresh(user)
            return web.json_response(user.to_dict(), status=201)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

app.router.add_post('/register', create_user)


async def login(request):
    
    try:
        data = await request.json()
    except ValueError as e:
        return web.json_response({"error": "Invalid JSON data"}, status=400)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=400)

    if 'email' not in data:
        return web.json_response({"error": "email is required"}, status=400)
    if 'password' not in data:
        return web.json_response({"error": "password is required"}, status=400)
    
    email = data['email']
    password = data['password']

    try:
        async with Session() as db_session:
            result = await db_session.execute(select(User).where(User.email == email))
            user = result.scalar_one_or_none()
            if user is None:
                return web.json_response({"error": "user not found"}, status=400)
            if not check_password_hash(user.password_hash, password):
                return web.json_response({"error": "invalid password"}, status=401)
            aiohttp_session = await get_session(request)
            aiohttp_session['user_id'] = user.id
            return web.json_response({"message": "login successful"}, status=200)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

app.router.add_post('/login', login)

async def main(request):
    return web.Response(text="Server is running")

app.router.add_get('/', main)

if __name__ == '__main__':
    web.run_app(app, host='localhost', port=5000)