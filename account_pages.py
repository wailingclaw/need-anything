"""Public WutNeed information pages. No session, scripts, database or third-party resources."""
from html import escape
from urllib.parse import quote

CONTACT = 'wailingclaw@gmail.com'
RULES_VERSION = '2026-12-14'
PAGES = {
    '/privacy': ('Privacy policy', 'Política de privacidad'),
    '/delete-account': ('Delete my account', 'Eliminar mi cuenta'),
    '/community': ('Community rules', 'Normas de convivencia'),
}
PRIVACY = [
    ('Account and access', 'Cuenta y acceso',
     'WutNeed? uses your username, profile, privacy choices, session cookies and password and recovery key hashes to sign you in, restore access and protect your account. If you allow discovery, people who know your exact username can find you.',
     'WutNeed? usa tu usuario, perfil, opciones de privacidad, cookies de sesión y versiones cifradas mediante hash de la contraseña y la clave de recuperación para identificarte y proteger la cuenta. Si lo permites, pueden encontrarte por tu nombre de usuario exacto.'),
    ('Who sees what', 'Quién ve qué',
     'We store connections, group memberships, invitations, messages and shopping activity to coordinate errands. Other participants see the details you share, including list items, item photos, your profile and trip activity. Blocking alone leaves shared list items and photos visible to both people. Choose Block and stop sharing to end that access. Copies already saved may remain. Review reply text before adding it to a shared list. Game progress is saved with your account. Score sharing is optional.',
     'Guardamos contactos, grupos, invitaciones, mensajes y actividad de compras para coordinar encargos. Los participantes ven lo compartido, incluidos artículos, sus fotos, tu perfil y la actividad de compra. Si solo bloqueas, ambos podrán ver los artículos y fotos de las listas compartidas. Elige Bloquear y dejar de compartir para quitar ese acceso. Pueden quedar copias guardadas. Revisa cada respuesta antes de añadirla a una lista compartida. El progreso del juego se guarda en tu cuenta. Compartir la puntuación es opcional.'),
    ('On this browser', 'En este navegador',
     'Saved items, prices, budgets, receipt totals and receipt photos are kept locally for your account. Signing out hides them but leaves them on the device. Unsent item drafts can stay in this browser for up to 30 minutes and clear on sign-out. Receipt photos stay on this browser even when you make a shopping backup. Older records without an account label stay separate. Appearance, accessibility and language choices can apply to the whole browser. Use a separate browser profile on shared devices. Exported backups can include private links and are not encrypted.',
     'Los artículos guardados, precios, presupuestos, importes y fotos de recibos se guardan localmente para tu cuenta. Cerrar sesión los oculta sin borrarlos. Los borradores de artículos pueden permanecer en este navegador hasta 30 minutos y se borran al cerrar sesión. Las fotos de recibos se quedan aquí aunque hagas una copia de las compras. Los datos antiguos sin cuenta se mantienen separados. Las preferencias de aspecto, accesibilidad e idioma pueden compartirse en el navegador. Usa perfiles separados en dispositivos compartidos. Las copias descargadas pueden incluir enlaces privados y no están cifradas.'),
    ('Optional tools', 'Herramientas opcionales',
     'Your device can provide photos or speech input. Your browser or its provider may process speech. Receipt scanning processes images on the device and may download recognition software from a third party. Recipe links are sent to our server to read public recipe pages. Only submit public links. Phone alerts use a browser subscription, device language and a push provider. Alerts may appear on a locked screen.',
     'Tu dispositivo puede proporcionar fotos o voz. El navegador o su proveedor puede procesar el audio. El escaneo procesa las imágenes en el dispositivo y puede descargar software de reconocimiento de terceros. El servidor consulta las páginas de recetas que envías. Usa solo enlaces públicos. Las notificaciones usan una suscripción del navegador, el idioma y un servicio de envío. Pueden aparecer en la pantalla bloqueada.'),
    ('Service providers and reports', 'Proveedores y denuncias',
     'The service uses Render for hosting and Supabase for database and photo storage. Providers may process network and operational information, such as IP addresses and request times. Emailing support shares your address and whatever you include with the support mailbox and email providers. Do not send passwords or recovery keys.',
     'Usamos Render para el alojamiento y Supabase para la base de datos y las fotos. Los proveedores pueden procesar datos de red y funcionamiento como direcciones IP y horas de solicitud. Si escribes a soporte, tu dirección y el contenido llegan al buzón de soporte y a proveedores de correo. No envíes contraseñas ni claves de recuperación.'),
    ('Keeping and removing information', 'Conservación y eliminación',
     'Account records are used while your account is active. Deleting the account removes your profile and access. Lists you own that only you can access will be deleted. Their item photos will be queued for deletion. Lists other people can access will stay. Copies others saved may remain. Deletion from this browser also attempts to clear the account’s local shopping data. Other devices, exported files, support correspondence and service backups are separate. Contact us about access, correction, deletion or retention.',
     'Usamos los datos de cuenta mientras esté activa. Al eliminarla se borran tu perfil y acceso. Se eliminarán las listas de tu propiedad a las que solo tú tienes acceso. Sus fotos quedarán pendientes de eliminación. Se conservarán las listas a las que otras personas tienen acceso. Pueden quedar copias de otras personas. Al eliminarla aquí también se intentan borrar los datos locales de compras de la cuenta. Otros dispositivos, archivos exportados, correos de soporte y copias del servicio son independientes. Escríbenos sobre acceso, corrección, eliminación o conservación.'),
]
DELETE = [
    ('Request deletion by email', 'Solicitar la eliminación por correo',
     'You can request deletion without installing or opening the app. Email the address below with your WutNeed? username and a request to delete the account and associated data. Press Send in your email app to submit the request. Opening a draft does not delete your account. Ownership must be verified before deletion. Never send your password, recovery key or a private list link.',
     'Puedes solicitar la eliminación sin instalar ni abrir la aplicación. Envía tu usuario de WutNeed? y la solicitud de eliminar la cuenta y sus datos al correo indicado. Pulsa Enviar en tu app de correo para hacer la solicitud. Abrir un borrador no elimina la cuenta. Se debe verificar la titularidad antes de eliminarla. Nunca envíes tu contraseña, clave de recuperación ni enlaces privados.'),
    ('Delete in the app', 'Eliminar en la aplicación',
     'Sign in and open My Profile → Settings → Delete account. Enter your password, check the confirmation and choose Permanently delete account. This cannot be undone.',
     'Inicia sesión y abre Mi perfil → Configuración → Eliminar cuenta. Ingresa la contraseña, marca la casilla y elige Eliminar cuenta para siempre. No se puede deshacer.'),
    ('What happens to my data?', '¿Qué ocurre con mis datos?',
     'You lose access to the profile, connections, messages and rewards. Lists you own that only you can access will be deleted. Their item photos will be queued for deletion. Shared lists, items, photos and past activity remain available to other members. Your current shopping trips stop and unused links to these lists expire. Files you downloaded, records on other browsers, unassigned older data, email correspondence and service backups are separate. Ask us about remaining records. To remove local copies, delete personal downloads and clear WutNeed site data on your own devices. Clearing site data can affect other profiles in the same browser.',
     'Pierdes acceso al perfil, contactos, mensajes y premios. Se eliminarán las listas de tu propiedad a las que solo tú tienes acceso. Sus fotos quedarán pendientes de eliminación. Los miembros conservan el acceso a listas compartidas, artículos, fotos y actividad anterior. Tus compras en curso se cancelan y los enlaces sin usar de esas listas caducan. Las descargas, datos de otros navegadores, datos antiguos sin asignar, correos y copias del servicio son independientes. Consulta por los registros restantes. Para quitar copias locales, elimina tus descargas y los datos del sitio en tus dispositivos. Esto puede afectar otros perfiles del navegador.'),
]
RULES = [
    ('Share with permission', 'Comparte con permiso',
     'Send invitations only to people who want them. Respect a decline or a block. Share only content you have permission to use. Keep private information, payment details, passwords and other people’s contact information out of shared content.',
     'Invita solo a quien desee participar. Respeta los rechazos y bloqueos. Comparte solo contenido que tengas permiso de usar. No publiques datos privados, de pago, contraseñas ni datos de contacto de otras personas.'),
    ('What is prohibited', 'Qué está prohibido',
     'No harassment, threats, hateful conduct, sexual exploitation, abusive images, impersonation, scams, spam or unlawful content. These rules apply to profiles, lists, photos, groups and messages.',
     'No se permiten el acoso, amenazas, odio, explotación sexual, imágenes abusivas, suplantación, estafas, spam ni contenido ilegal. Estas reglas se aplican a perfiles, listas, fotos, grupos y mensajes.'),
    ('Block or report', 'Bloquear o denunciar',
     'Use My People to block someone. Use Report in a conversation, Members on a shared list or My Profile → Help & Support → Report a concern. Review the email draft and send it, or use the address below. Include the minimum information needed. Reports may lead to removal of content or loss of access.',
     'En Personas puedes bloquear a alguien. Usa Denunciar en una conversación, Miembros de una lista compartida o Mi perfil → Ayuda y soporte → Denunciar un problema. Revisa y envía el correo o usa la dirección indicada. Incluye solo lo necesario. Las denuncias pueden provocar la eliminación de contenido o la pérdida de acceso.'),
]

def render_page(path, spanish=False):
    lang='es' if spanish else 'en'
    idx=int(spanish)
    def tr(en,es):
        return es if spanish else en
    title=PAGES[path][idx]
    rows={'/privacy':PRIVACY, '/delete-account':DELETE, '/community':RULES}[path]
    blocks=[]
    for i,row in enumerate(rows):
        blocks.append(f'<section><h2>{escape(row[idx])}</h2><p>{escape(row[2+idx])}</p></section>')
        if i==(0 if path=='/delete-account' else len(rows)-1):
            subject=quote('WutNeed? · '+title)
            blocks.append(f'<a class="mail" href="mailto:{CONTACT}?subject={subject}">{CONTACT}</a>')
    links=''.join(f'<a href="{route}?lang={lang}">{label[idx]}</a>' for route,label in PAGES.items() if route!=path)
    return f"""<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><title>{title} · WutNeed?</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#09080c;color:#faf8ff;font:1.08rem/1.6 system-ui,sans-serif}}
main{{max-width:43rem;margin:auto;padding:clamp(1.2rem,5vw,2.5rem)}}header,footer{{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:.45rem}}
header strong{{font-size:1.4rem}}h1{{font-size:clamp(2rem,7vw,3rem);letter-spacing:-.03em;line-height:1.12;margin:2rem 0 .65rem}}
h2{{font-size:1.17rem;margin:0;color:#ebdbff}}section{{border-top:1px solid #42384f;margin-top:1.4rem;padding-top:1.25rem}}
p{{color:#ddd7e7;margin:.45rem 0}}small{{color:#c9c0d7}}a{{display:inline-flex;align-items:center;color:#e1c9ff;text-underline-offset:4px;min-height:44px;overflow-wrap:anywhere}}
.mail{{display:block;background:#d8bdff;color:#211332;padding:.86rem 1rem;border-radius:1rem;text-align:center;font-weight:650;margin:1rem 0}}
a:focus-visible{{outline:3px solid #92f4d8;outline-offset:3px}}footer{{margin-top:2rem;border-top:1px solid #42384f;padding-top:1rem}}
</style></head><body><main><header><strong>WutNeed?</strong><a lang="{tr('es','en')}" href="{path}?lang={tr('es','en')}">{tr('Español','English')}</a></header>
<h1>{title}</h1><small>The Gesture · {tr('December 17, 2026','17 de diciembre de 2026')}</small>
{''.join(blocks)}<footer>{links}<a href="/">{tr('Open WutNeed?', 'Abrir WutNeed?')}</a></footer></main></body></html>""".encode('utf-8')
