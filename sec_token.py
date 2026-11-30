import secrets

def generate_token():
    token = secrets.token_hex(32)
    print("=" * 50)
    print("Your secure CRAWLMASTER_TOKEN is:")
    print(token)
    print("=" * 50)
    print("Copy this token and add it to Koyeb's Environment Variables.")

if __name__ == "__main__":  
    generate_token()
