#include "ZoneProbe.h"

#include "Engine/NetConnection.h"
#include "Engine/World.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/PlayerState.h"
#include "HAL/PlatformProcess.h"
#include "HAL/PlatformTime.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"

DEFINE_LOG_CATEGORY_STATIC(LogZoneProbe, Log, All);

namespace
{
constexpr double WarmupSeconds = 5.0;
constexpr double SampleSeconds = 30.0;
constexpr float ProbeIntervalSeconds = 0.2f;
const TCHAR* const PeerNames[] = { TEXT("ClientA"), TEXT("ClientB") };

int32 PeerIndex(const APlayerState* State)
{
    if (State && State->GetPlayerName() == PeerNames[0])
    {
        return 0;
    }
    if (State && State->GetPlayerName() == PeerNames[1])
    {
        return 1;
    }
    return INDEX_NONE;
}

FString CommandResultName(EZoneCommandResult Result)
{
    return StaticEnum<EZoneCommandResult>()->GetNameStringByValue(static_cast<int64>(Result));
}

double P95(const TArray<double>& Sorted)
{
    return Sorted[FMath::CeilToInt(Sorted.Num() * 0.95) - 1];
}
}

AZoneProbeController::AZoneProbeController()
{
    PrimaryActorTick.bCanEverTick = true;
}

void AZoneProbeController::BeginPlay()
{
    Super::BeginPlay();
    bRunZoneCommands = FParse::Param(FCommandLine::Get(), TEXT("RojZoneCommands"));
}

void AZoneProbeController::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    if (GetNetMode() != NM_Client || !GetLocalPlayer() || PeerIndex(PlayerState) == INDEX_NONE)
    {
        return;
    }

    UntilProbe -= DeltaSeconds;
    if (UntilProbe <= 0.0f)
    {
        UntilProbe = ProbeIntervalSeconds;
        ServerProbe(++SentRequests);
    }
}

void AZoneProbeController::ServerProbe_Implementation(int32 Sequence)
{
    if (PeerIndex(PlayerState) != INDEX_NONE && Sequence == AcceptedRequests + 1)
    {
        ++AcceptedRequests;
        ClientReceipt(AcceptedRequests);
    }
}

void AZoneProbeController::ClientReceipt_Implementation(int32 Sequence)
{
    if (Sequence != ReceivedReceipts + 1)
    {
        UE_LOG(LogZoneProbe, Error, TEXT("ROJ_RECEIPT_GAP expected=%d received=%d"), ReceivedReceipts + 1, Sequence);
        return;
    }
    ++ReceivedReceipts;
    if (bRunZoneCommands && ReceivedReceipts == 1)
    {
        SendNextZoneCommand();
    }
    if (const AGameStateBase* State = GetWorld()->GetGameState())
    {
        int32 PeerMask = 0;
        for (const APlayerState* Peer : State->PlayerArray)
        {
            const int32 Index = PeerIndex(Peer);
            if (Index != INDEX_NONE)
            {
                PeerMask |= 1 << Index;
            }
        }
        if (PeerMask == 3 && (!bSawBothPeers || Sequence % 25 == 0))
        {
            bSawBothPeers = true;
            UE_LOG(LogZoneProbe, Display, TEXT("ROJ_CLIENT pid=%u name=%s zone=%s peers=ClientA,ClientB receipt=%d"),
                FPlatformProcess::GetCurrentProcessId(), *PlayerState->GetPlayerName(),
                *GetWorld()->GetOutermost()->GetName(), Sequence);
        }
    }
}

bool AZoneProbeController::CanRunZoneCommand() const
{
    return bRunZoneCommands && GetNetMode() == NM_DedicatedServer && GetNetConnection() && PlayerState;
}

void AZoneProbeController::ServerMoveTo_Implementation(int32 Destination)
{
    if (CanRunZoneCommand())
    {
        const FZoneCommandState Before = CommandState;
        const EZoneCommandResult Result = CommandState.MoveTo(Destination);
        ReportZoneCommand(TEXT("move"), FString::FromInt(Destination), Result, Before);
    }
}

void AZoneProbeController::ServerUseSupply_Implementation(FName Target)
{
    if (CanRunZoneCommand())
    {
        const FZoneCommandState Before = CommandState;
        const EZoneCommandResult Result = CommandState.UseSupply(Target);
        ReportZoneCommand(TEXT("practice"), Target.ToString(), Result, Before);
    }
}

void AZoneProbeController::ReportZoneCommand(const TCHAR* Command, const FString& Input,
    EZoneCommandResult Result, const FZoneCommandState& Before)
{
    UE_LOG(LogZoneProbe, Display,
        TEXT("ROJ_COMMAND name=%s command=%s input=%s result=%s before=%d,%d after=%d,%d"),
        *PlayerState->GetPlayerName(), Command, *Input, *CommandResultName(Result),
        Before.GetPosition(), Before.GetSupplies(), CommandState.GetPosition(), CommandState.GetSupplies());
    ClientZoneCommandResult(Result, CommandState.GetPosition(), CommandState.GetSupplies());
}

void AZoneProbeController::ClientZoneCommandResult_Implementation(EZoneCommandResult Result,
    int32 Position, int32 Supplies)
{
    if (bRunZoneCommands && bWaitingForZoneResult && PlayerState)
    {
        UE_LOG(LogZoneProbe, Display, TEXT("ROJ_COMMAND_RECEIPT pid=%u name=%s result=%s state=%d,%d"),
            FPlatformProcess::GetCurrentProcessId(), *PlayerState->GetPlayerName(),
            *CommandResultName(Result), Position, Supplies);
        bWaitingForZoneResult = false;
        SendNextZoneCommand();
    }
}

void AZoneProbeController::SendNextZoneCommand()
{
    struct FCommand
    {
        const TCHAR* Target;
        int32 Destination = 0;
    };
    static const FCommand Commands[] = {
        {nullptr, 3},
        {TEXT("PracticePost")},
        {nullptr, 1},
        {TEXT("DecorativePost")},
        {TEXT("PracticePost")},
        {TEXT("PracticePost")},
        {nullptr, -1},
        {TEXT("EmptyStand")},
    };

    if (NextZoneCommand < UE_ARRAY_COUNT(Commands))
    {
        const FCommand& Command = Commands[NextZoneCommand++];
        bWaitingForZoneResult = true;
        if (Command.Target)
        {
            ServerUseSupply(FName(Command.Target));
        }
        else
        {
            ServerMoveTo(Command.Destination);
        }
    }
}

AZoneProbeMode::AZoneProbeMode()
{
    PlayerControllerClass = AZoneProbeController::StaticClass();
    DefaultPawnClass = nullptr;
    bStartPlayersAsSpectators = true;
}

void AZoneProbeMode::StartPlay()
{
    Super::StartPlay();
    if (GetNetMode() == NM_DedicatedServer)
    {
        FWorldDelegates::OnWorldTickStart.AddUObject(this, &AZoneProbeMode::OnTickStart);
        FWorldDelegates::OnWorldTickEnd.AddUObject(this, &AZoneProbeMode::OnTickEnd);
        UE_LOG(LogZoneProbe, Display, TEXT("ROJ_READY pid=%u mode=DedicatedServer server_build=%d zone=%s"),
            FPlatformProcess::GetCurrentProcessId(), UE_SERVER, *GetWorld()->GetOutermost()->GetName());
    }
}

void AZoneProbeMode::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
    FWorldDelegates::OnWorldTickStart.RemoveAll(this);
    FWorldDelegates::OnWorldTickEnd.RemoveAll(this);
    Super::EndPlay(EndPlayReason);
}

void AZoneProbeMode::PostLogin(APlayerController* NewPlayer)
{
    Super::PostLogin(NewPlayer);
    if (UNetConnection* Connection = NewPlayer->GetNetConnection())
    {
        UE_LOG(LogZoneProbe, Display, TEXT("ROJ_JOIN name=%s endpoint=%s zone=%s"),
            *NewPlayer->PlayerState->GetPlayerName(), *Connection->LowLevelGetRemoteAddress(true),
            *GetWorld()->GetOutermost()->GetName());
    }
}

void AZoneProbeMode::OnTickStart(UWorld* World, ELevelTick, float)
{
    if (World == GetWorld() && !bReported)
    {
        TickStartedAt = FPlatformTime::Seconds();
    }
}

void AZoneProbeMode::OnTickEnd(UWorld* World, ELevelTick, float)
{
    if (World != GetWorld() || bReported || TickStartedAt == 0.0)
    {
        return;
    }
    const double TickEndedAt = FPlatformTime::Seconds();
    const double WorkMs = (TickEndedAt - TickStartedAt) * 1000.0;
    const AGameStateBase* State = World->GetGameState();

    AZoneProbeController* Peers[2] = {};
    if (State && State->PlayerArray.Num() == 2)
    {
        for (auto Iterator = World->GetPlayerControllerIterator(); Iterator; ++Iterator)
        {
            auto* Controller = Cast<AZoneProbeController>(Iterator->Get());
            const int32 Index = Controller ? PeerIndex(Controller->PlayerState) : INDEX_NONE;
            if (Index != INDEX_NONE && Controller->GetAcceptedRequests() > 0 && Controller->GetNetConnection())
            {
                Peers[Index] = Controller;
            }
        }
    }
    if (!Peers[0] || !Peers[1])
    {
        if (SampleStartedAt != 0.0)
        {
            UE_LOG(LogZoneProbe, Error, TEXT("ROJ_INVALID peer missing during sample"));
            bReported = true;
        }
        WarmupStartedAt = 0.0;
        return;
    }

    if (WarmupStartedAt == 0.0)
    {
        WarmupStartedAt = TickEndedAt;
    }
    if (SampleStartedAt == 0.0)
    {
        if (TickEndedAt - WarmupStartedAt >= WarmupSeconds)
        {
            for (int32 Index = 0; Index < 2; ++Index)
            {
                UNetConnection* Connection = Peers[Index]->GetNetConnection();
                Baselines[Index] = {Connection, uint32(Connection->InTotalBytes),
                    uint32(Connection->OutTotalBytes), Peers[Index]->GetAcceptedRequests()};
            }
            SampleStartedAt = TickEndedAt;
            PreviousTickStartedAt = TickStartedAt;
            UE_LOG(LogZoneProbe, Display, TEXT("ROJ_SAMPLE_START warmup_s=%.3f"), TickEndedAt - WarmupStartedAt);
        }
        return;
    }

    for (int32 Index = 0; Index < 2; ++Index)
    {
        if (Peers[Index]->GetNetConnection() != Baselines[Index].Connection.Get())
        {
            UE_LOG(LogZoneProbe, Error, TEXT("ROJ_INVALID peer connection changed during sample"));
            bReported = true;
            return;
        }
    }
    TickWorkMs.Add(WorkMs);
    TickIntervalMs.Add((TickStartedAt - PreviousTickStartedAt) * 1000.0);
    PreviousTickStartedAt = TickStartedAt;

    if (TickEndedAt - SampleStartedAt >= SampleSeconds)
    {
        Report(TickEndedAt - SampleStartedAt, Peers[0], Peers[1]);
        bReported = true;
    }
}

void AZoneProbeMode::Report(double Elapsed, AZoneProbeController* ClientA, AZoneProbeController* ClientB)
{
    TickWorkMs.Sort();
    TickIntervalMs.Sort();
    double TotalWorkMs = 0.0;
    for (const double WorkMs : TickWorkMs)
    {
        TotalWorkMs += WorkMs;
    }
    UE_LOG(LogZoneProbe, Display,
        TEXT("ROJ_WINDOW seconds=%.6f ticks=%d work_mean_ms=%.6f work_p95_ms=%.6f work_max_ms=%.6f interval_p95_ms=%.6f"),
        Elapsed, TickWorkMs.Num(), TotalWorkMs / TickWorkMs.Num(), P95(TickWorkMs),
        TickWorkMs.Last(), P95(TickIntervalMs));

    AZoneProbeController* const Peers[] = {ClientA, ClientB};
    for (int32 Index = 0; Index < 2; ++Index)
    {
        const FPeerBaseline& Baseline = Baselines[Index];
        const UNetConnection* Connection = Peers[Index]->GetNetConnection();
        const uint32 Incoming = uint32(Connection->InTotalBytes) - Baseline.InBytes;
        const uint32 Outgoing = uint32(Connection->OutTotalBytes) - Baseline.OutBytes;
        UE_LOG(LogZoneProbe, Display,
            TEXT("ROJ_BYTES name=%s in_bytes=%u out_bytes=%u in_Bps=%.3f out_Bps=%.3f requests=%d last_sequence=%d"),
            PeerNames[Index], Incoming, Outgoing, Incoming / Elapsed, Outgoing / Elapsed,
            Peers[Index]->GetAcceptedRequests() - Baseline.Requests, Peers[Index]->GetAcceptedRequests());
    }
}
