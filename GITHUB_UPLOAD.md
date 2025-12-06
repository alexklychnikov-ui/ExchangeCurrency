# Инструкция по загрузке проекта на GitHub

## Вариант 1: Через Git Bash или PowerShell

1. Откройте Git Bash или PowerShell в папке проекта:
```bash
cd C:\Python\Projects\Zerocode\ExchangeCurrency
```

2. Инициализируйте репозиторий и отправьте на GitHub:
```bash
git init
git add .
git commit -m "Initial commit: Travel Wallet Bot"
git branch -M main
git remote add origin https://github.com/alexklychnikov-ui/ExchangeCurrency.git
git push -u origin main
```

3. При запросе аутентификации введите свой GitHub username и personal access token

## Вариант 2: Через GitHub Desktop

1. Скачайте и установите GitHub Desktop: https://desktop.github.com/
2. Откройте GitHub Desktop
3. File → Add Local Repository → выберите `C:\Python\Projects\Zerocode\ExchangeCurrency`
4. Если папка не является репозиторием, нажмите "Create a repository"
5. Publish repository → введите имя `ExchangeCurrency`
6. Нажмите "Publish repository"

## Вариант 3: Через веб-интерфейс GitHub

1. Перейдите на https://github.com/alexklychnikov-ui/ExchangeCurrency
2. Нажмите "uploading an existing file"
3. Перетащите файлы в браузер:
   - bot.py
   - current_api.py
   - README.md
   - requiments.txt
   - .gitignore
4. Введите commit message: "Initial commit: Travel Wallet Bot"
5. Нажмите "Commit changes"

## Файлы для загрузки

✅ bot.py
✅ current_api.py  
✅ README.md
✅ requiments.txt
✅ .gitignore

❌ НЕ загружайте:
- .env (секретные ключи)
- travel_wallet.db (база данных)
- work_log.txt (личный лог)
- venv/ (__pycache__/, .vscode/)

## Проверка

После загрузки проверьте, что на GitHub видны:
- README.md с описанием
- Исходный код (bot.py, current_api.py)
- .gitignore
- requiments.txt
