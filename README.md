# Openbank Collections Dashboard

Aplicación local para consultar la gestión de cobranza y los pagos de Openbank. Haz doble clic en **Abrir Dashboard.command** para iniciar el servidor y abrir el dashboard en http://127.0.0.1:8765. También puedes iniciar el servidor desde esta carpeta con `.venv/bin/python -m openbank`. Cierra el proceso con Ctrl+C en Terminal.

## Datos iniciales

El archivo Openbank_Report (13).xlsx contiene diez hojas visibles y ocultas. El dashboard carga los cortes y tramos desde **Fuentes**, contrasta los totales con **Resumen** y muestra la serie de **Operación diaria**. Las cachés de llamadas contienen datos superpuestos y se revisan sin volver a sumar sus cifras. El detalle de atribución a nivel de cuenta queda en el archivo original. El histórico conserva las fechas tal como aparecen en el reporte. Puedes ver el uso de cada hoja desde **Histórico de sincronizaciones**.

En el reporte, el estado PAGADO mide regularización, y el saldo regularizado corresponde al saldo de referencia de esas cuentas. Los cambios observados a PAGADO dentro de tres días del contacto son asociaciones por canal. El cálculo de efectivo recuperado exige transacciones conciliadas. PTP válido en el reporte significa intención A, monto positivo y fecha válida, con deduplicación por cuenta. En Corte 3, el comentario de 1 PV menciona 85 cuentas regularizadas, mientras que las tablas numéricas registran 84, cifra usada por la aplicación.

Los cuatro cortes son poblaciones distintas. Las cifras por corte y tramo requieren esas dimensiones. En el reporte histórico, las fechas y el canal filtran la actividad diaria sin recalcular los cortes. La serie diaria corresponde a la cartera actual del reporte y se mantiene independiente del corte. Los datos Welcome Call y la asociación por canal son resúmenes globales con alcance indicado en pantalla. Los datos históricos y los registros operativos están disponibles en el selector de vista cuando ambos existen, de modo que las cifras agregadas y el detalle que puede solaparse se consultan en sus respectivos ámbitos.

## Conexiones

- **Carga directa.** Selecciona uno o varios Excel XLSX o CSV UTF-8 del mismo origen. La barra muestra el avance y el resultado de cada archivo. Las cargas se procesan desde disco y se deduplican dentro de su fuente.
- **Carpeta local.** Copia la ruta de una carpeta de Finder, pégala en **Carpeta local** y pulsa **Guardar ruta**. Después pulsa **Sincronizar carpeta local**. La barra muestra los archivos procesados, importados, duplicados y con errores. La ruta inicial es `data/inbox`.
- **Google Drive.** En Google Cloud, habilita Google Drive API y crea un cliente OAuth de tipo **Aplicación de escritorio**. Si el proyecto está en modo de pruebas, agrega tu cuenta a los usuarios de prueba. Desde el dashboard abierto en Safari o Chrome, carga el JSON de ese cliente en **Centro de conexiones → Acceso mediante API de Google Drive**, pulsa **Iniciar sesión para la API** y concede acceso de lectura. Guarda el enlace o ID de la carpeta y pulsa **Sincronizar mediante API**. Google solicita permiso de lectura de Drive. El dashboard consulta la carpeta indicada y admite XLSX, CSV y exportaciones a XLSX de Google Sheets. El dashboard también acepta una cuenta de servicio configurada mediante `GOOGLE_APPLICATION_CREDENTIALS`.
  - Si las carpetas te las compartieron, abre **Compartido conmigo** desde el Centro de conexiones y elige en Google la cuenta que tiene acceso. El selector **Carpeta guardada** abre la carpeta que elijas. **Editar enlace** conserva el perfil indicado en el enlace de Drive y su clave de recurso cuando corresponda. Puedes descargar los Excel o CSV e importarlos desde el dashboard.
  - Para sincronizar desde macOS con esa misma cuenta, inicia sesión en **Google Drive para escritorio** y copia desde Finder la ruta de la carpeta. Guárdala en **Sincronizar desde Finder**. La sincronización lee los Excel y CSV de esa carpeta. Descarga las hojas nativas de Google como Excel.
  - En **Centro de conexiones** puedes registrar varias carpetas y asignarles un nombre y una ruta de Finder independientes. Puedes sincronizarlas por separado o juntas. Al cruzar llamadas de Calling y de los archivos, usa el mismo identificador de llamada. La aplicación conserva una fila por ID y registra conflictos cuando un mismo ID corresponde a dos cuentas.
  - Pulsa **Sincronizar carpeta** en la tarjeta correspondiente o **Sincronizar todas por API** si ya autorizaste Google. Cada tarjeta muestra su progreso y el total de archivos importados, duplicados y con errores.
  - Las exportaciones diarias de **Correo** y **SMS** se importan directamente desde sus archivos `.csv.gz`. Consulta los totales y su detalle por fecha en **Actividad de Correo y SMS** con **Google Drive** seleccionado. Los indicadores se cuentan por identificador de mensaje. Los clics de SMS se muestran como una métrica propia.
  - Las exportaciones **Openbank Call Details NER** de Llamadas se importan desde `.csv` o `.csv.gz`. El importador usa el ID del intento, la hora local y el código de intención. Los registros sin marcación y las filas sin ID o fecha se indican en el historial.
  - Los JSON de reserva y resultado de rutas se muestran en **Despachos de Quita**, dentro del Histórico de sincronizaciones. La carga registra los estados informados por el archivo.
  - **Base y pagos** es la carpeta de las transacciones conciliadas. Sincronízala desde Finder o por API, según el acceso configurado. Si descargas archivos desde esa carpeta, usa **Importar archivos descargados** para registrarlos con ese origen. Consulta el efectivo recuperado en **Información de pagos** con **Google Drive** seleccionado.
  - Los layouts `Openbank_AAAAMMDD` y `Openbank_AAAAMMDD_Shot_N` se registran por corte. Selecciona el corte para comparar las cuentas y el saldo adeudado informado. El campo `Estatus` con valor PAGADO se usa para regularización. El efectivo recuperado requiere registros de transacciones conciliadas.
- **Calling de AiRudder.** En **Centro de conexiones**, guarda la APPKey y el APPSecret de Openbank y pulsa **Sincronizar todas las tareas**. La aplicación recorre los listados paginados de Calling estándar y Workflow. Al terminar la primera importación, el dashboard abre en **Registros de operación** con todos los intentos sincronizados. En esa vista puedes filtrar por campaña o **Tarea de Calling**. Se usa el nombre de Workflow como campaña para sus tareas. En Calling estándar se usa el nombre de la tarea como agrupación. En **Identificación de cuentas** puedes elegir un campo alternativo para las tareas sin `case_id`. Los intentos sin cuenta se contabilizan por ID de llamada y los indicadores que requieren identificar todas las cuentas muestran N/D. Los errores e intentos sin ID verificable se detallan en el historial. Contactabilidad requiere un resultado explícito de contacto. RPC, PTP y motivos requieren el mapeo de los campos específicos de la operación.

Los archivos de configuración y la autorización local de Google se guardan en `data/` con permisos de lectura y escritura limitados al usuario de macOS. **Quitar acceso local** borra la autorización guardada por el dashboard. Para retirar también el permiso de la aplicación en Google, revísalo en la sección de conexiones de tu cuenta de Google.

La sincronización de Calling se ejecuta en segundo plano. Puedes recargar o cerrar la pestaña y consultar el progreso al volver. Si reinicias el servidor, el trabajo pendiente se reanuda y omite las tareas ya registradas en esa ejecución.
Calling primero detecta las tareas y luego muestra cuántas ha revisado, cuántas faltan del listado, el porcentaje y el nombre de la tarea activa. Si AiRudder devuelve un listado incompleto, la pantalla indica el alcance de ese porcentaje.

Cuando hay registros de operación, el dashboard abre con los datos importados. Las llamadas se agrupan por fecha, campaña y tarea. Usa el selector **Datos** para volver al reporte histórico cuando esté disponible.

En **Dashboard** y **Métricas de bot**, **Calling(AIRudder)** es la fuente inicial. También puedes seleccionar **Google Drive** o **Local**. En **Información de pagos** puedes elegir **Local** o **Google Drive**. Local incluye las cargas manuales y la carpeta de entrada.

## Informe de cobranza

El **Informe de cobranza** abre con la fuente Local. Resume el periodo y muestra el embudo por tramo, la intensidad diaria y los motivos de contacto efectivo. Las tasas operativas del embudo requieren que la etapa se pueda vincular a los clientes asignados. El histórico muestra el estatus PAGADO como regularización. El efectivo requiere transacciones conciliadas.

El informe explica qué dato necesita cada indicador que muestra N/D. Las exportaciones de llamadas de Drive aportan el tramo cuando viene informado y permiten verificar promesas con intención A, monto positivo y fecha válida. La mejor hora usa los intentos que tienen hora e intención y muestra la cobertura si es parcial.

La presentación de Openbank se organiza en **Preventiva y 1PV**, **Bucket 2 o más** (2PV, 3PV y WO) e **Intensidad de gestión**. El indicador **Efectividad** compara clientes que pagaron con los asignados de la misma cohorte. **Efectividad de promesa** mide promesas cumplidas entre promesas válidas con datos de resultado. La fila **Bucket 2 o más** deduplica al cliente antes de calcular la intensidad.

La intensidad diaria divide los intentos entre los pares cliente y fecha con una llamada. El máximo corresponde a los intentos hechos a un cliente en un día. Para calcular el horario, importa `hora_llamada` en hora local (entero de 0 a 23) y la `intencion`. Para calcular SMS y Blaster, sube una hoja **Mensajes** o un CSV con `id_mensaje`, `cuenta_id`, `fecha`, `canal` (SMS o Blaster) y las dimensiones de la operación. Usa una fila por SMS enviado o intento de Blaster. El informe cuenta los eventos que corresponden a los clientes marcados.

**Contacto efectivo de Openbank.** Una llamada con intención informada cuenta como contacto efectivo salvo G, F y S. Para cargas de llamadas, usa la columna `intencion`. La vista muestra la cobertura de la clasificación y cuenta cada cuenta identificada una vez dentro de la selección.

Al sincronizar Drive, el Centro de conexiones muestra las carpetas revisadas, el avance dentro de la carpeta activa y el resultado de cada archivo. Mientras el servidor esté abierto, puedes volver a consultar la barra tras recargar la página.

## Importación de registros

Un Excel puede incluir varias hojas y cada CSV representa una tabla. Los encabezados de los cinco formatos se muestran en la pantalla de importación. Usa un identificador estable por registro, agrega `cuenta_id` y conserva como texto los identificadores con ceros iniciales. Usa fechas de Excel o AAAA-MM-DD, código de moneda ISO y montos con punto decimal. La aplicación acepta sí/no, true/false y 1/0 para campos booleanos. Los estados de promesas son cumplida, incumplida o pendiente. Los campos vacíos representan información no disponible.

Las dimensiones se asignan en la entrada de cada evento. Los indicadores que cruzan datasets requieren identificadores de cuenta compatibles y el mismo corte cuando se informa. Los montos agregados requieren una moneda común. La cobertura y el saldo asignado requieren seleccionar un corte si se cargan varias cohortes. La aplicación registra si un archivo se importó, se omitió por duplicado o no pasó la validación.

## Integración

La API FastAPI versionada en `/api/v1` ofrece los paneles, los filtros, la ingestión y el historial. La especificación está en `/openapi.json`. La aplicación está limitada al equipo local. SQLite guarda los registros en `data/openbank.sqlite3`. Los adaptadores de fuentes, las reglas de importación y el cálculo de métricas son módulos independientes.
