import os


def get_allowed_hosts():
    
    hosts_env = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1')
    allowed_hosts = [host.strip() for host in hosts_env.split(',') if host.strip()]
    
    if os.environ.get('ALLOWED_HOSTS_ENABLE_WILDCARD', '').lower() == 'true' and '*' not in allowed_hosts:
        allowed_hosts.insert(0, '*')
    
    return allowed_hosts
