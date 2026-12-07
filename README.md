# Pulso

Pulso es una ticketera de software libre para un artista u organización. Cada instalación tiene su propia agenda, base de datos y cuenta de Stripe. La aplicación está en español y cobra en euros.

## Probar en local

Hace falta Python 3.12. La configuración de desarrollo usa SQLite y muestra el correo de confirmación en la consola.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:3000
```

Abre la [agenda](http://localhost:3000/), el [panel de administración](http://localhost:3000/admin/) o el [escáner](http://localhost:3000/acceso/). La agenda de demostración contiene conciertos ficticios y permite reservar entradas gratuitas sin configurar Stripe. Para usar la cámara desde un móvil, abre la aplicación mediante HTTPS. La cámara también funciona en `localhost` en el mismo dispositivo.

## Instalar en tu servidor

Necesitas Docker con Compose, un dominio que apunte al servidor y los puertos 80 y 443 accesibles. Caddy gestiona HTTPS y PostgreSQL conserva los datos en un volumen de Docker.

1. Copia `.env.example` a `.env`.
2. Pon tu dominio en `PULSO_DOMAIN`. Genera dos valores distintos con `openssl rand -hex 48` para `PULSO_SECRET_KEY` y `POSTGRES_PASSWORD`. Conserva el archivo en el servidor con acceso restringido.
3. Rellena la configuración SMTP y la dirección `DEFAULT_FROM_EMAIL`. Si el proveedor usa TLS implícito en el puerto 465, pon `EMAIL_USE_TLS=0` y `EMAIL_USE_SSL=1`.
4. Construye e inicia la aplicación. La primera puesta en marcha crea las tablas de PostgreSQL.

   ```bash
   docker compose up -d --build --wait
   docker compose exec web python manage.py createsuperuser
   ```

5. Entra en `/admin/`. Crea primero un concierto y después las fechas y sus tipos de entrada. Publica el concierto y las fechas para mostrarlos en la agenda. Para cada tipo puedes definir su cupo, precio y periodo de venta. Los tipos comparten el aforo de la fecha.

El servicio `tareas` reconcilia el estado de Stripe y reintenta los correos pendientes. Puedes consultar su actividad con `docker compose logs -f tareas`. Para guardar una copia de la base de datos, usa `docker compose exec -T db pg_dump -U pulso -d pulso > pulso.sql` y protege la copia junto con tu configuración.

Personaliza el nombre que aparece en la agenda con `PULSO_SITE_NAME`. Si quieres ofrecer el código desde la web, `PULSO_SOURCE_URL` añade al pie de página un enlace HTTPS al repositorio de esa instalación.

### Stripe

Configura primero Stripe en modo de prueba con la cuenta del organizador. Guarda su clave secreta en `STRIPE_SECRET_KEY`. Crea un destino de webhooks de cuenta que apunte a `https://TU-DOMINIO/stripe/webhook/` y guarda su secreto de firma en `STRIPE_WEBHOOK_SECRET`.

Selecciona estos eventos en Stripe.

- `checkout.session.completed`
- `checkout.session.expired`
- `checkout.session.async_payment_succeeded`
- `checkout.session.async_payment_failed`
- `charge.refunded`
- `refund.created`
- `refund.updated`
- `refund.failed`

Aplica los cambios con `docker compose up -d`. Verifica una compra de pago y su reembolso en una instalación de prueba. En producción, configura las claves y el destino del modo real. Stripe Checkout procesa el pago con tarjeta. Las plazas de una compra pendiente se reservan durante la sesión y se liberan cuando Stripe confirma la caducidad.

### Puerta y reembolsos

- **Puerta.** En `/admin/`, asigna el permiso «Puede validar entradas» a un usuario o grupo de puerta. El personal puede abrir `/acceso/` en el móvil, iniciar sesión, elegir una fecha y escanear el QR o introducir el código manualmente. Puede añadir la aplicación a la pantalla de inicio desde el menú del navegador. La validación necesita conexión a internet.
- **Reembolsos.** En `/admin/`, un usuario del panel que pueda consultar pedidos y tenga el permiso «Puede reembolsar pedidos» puede tramitar un reembolso completo desde el pedido. La misma acción cancela los pedidos gratuitos. Los QR del pedido dejan de admitirse al tramitar el reembolso. Las entradas ya validadas siguen ocupando su plaza en el aforo.

## Pruebas

Ejecuta `python manage.py test`. La comprobación de compras simultáneas usa PostgreSQL y se omite con SQLite. Para ejecutarla, configura la conexión mediante `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER` y `POSTGRES_PASSWORD`. El usuario de pruebas debe poder crear la base de datos de pruebas de Django.

## Licencia

El código de Pulso se distribuye bajo [GNU AGPL 3.0](LICENSE). Las bibliotecas de terceros conservan sus licencias.
